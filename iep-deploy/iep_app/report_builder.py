"""Reusable report configuration and validated tracker measurement helpers."""
import json
from datetime import date
from io import BytesIO
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas
from .db import connect
from .tracker import GOALS, weighted_rate

MEASUREMENTS = {
    "Behavior success (%)": ("rate", "behavior_s", "behavior_t", "%"),
    "Adaptive success (%)": ("rate", "adaptive_s", "adaptive_t", "%"),
    "Social emotional success (%)": ("rate", "sel_s", "sel_t", "%"),
    "Elopement incidents": ("sum", "elopement", None, "incidents"),
    "Non-compliance incidents": ("sum", "noncompliance", None, "incidents"),
    "Staying in assigned area (%)": ("yesno", "stayed", None, "%"),
    "Para support level": ("category", "para_level", None, "observations"),
}
CHARTS = ["Line", "Grouped bar", "Stacked bar", "Horizontal bar", "Distribution", "Table"]

def ensure_templates_table():
    with connect() as db:
        db.execute("CREATE TABLE IF NOT EXISTS report_templates (id INTEGER PRIMARY KEY, student_id INTEGER NOT NULL, name TEXT NOT NULL, config_json TEXT NOT NULL, updated_at TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(student_id,name), FOREIGN KEY(student_id) REFERENCES students(id) ON DELETE CASCADE)")

def aggregate(rows, measurement, frequency="Daily"):
    kind, key, den, unit = MEASUREMENTS[measurement]
    groups={}
    for r in rows:
        d=date.fromisoformat(r["record_date"])
        if frequency=="Weekly": label=f"{d.isocalendar().year}-W{d.isocalendar().week:02d}"
        elif frequency=="Monthly": label=d.strftime("%Y-%m")
        else: label=d.isoformat()
        groups.setdefault(label, []).append(r)
    out=[]
    for label,rs in sorted(groups.items()):
        if kind=="rate":
            s,t,_=weighted_rate(rs,key,den); value=100*s/t if t else None
            out.append({"Date":label,"Measurement":measurement,"Value":value,"Successes":s if t else None,"Opportunities":t if t else None,"Unit":unit})
        elif kind=="sum":
            vals=[r[key] for r in rs if r.get(key) is not None]; out.append({"Date":label,"Measurement":measurement,"Value":sum(vals) if vals else None,"Unit":unit})
        elif kind=="yesno":
            vals=[r[key] for r in rs if r.get(key) in ("Y","N")]; out.append({"Date":label,"Measurement":measurement,"Value":100*sum(x=="Y" for x in vals)/len(vals) if vals else None,"Observed":len(vals),"Unit":unit})
        else:
            vals=[r[key] for r in rs if r.get(key)]; out.append({"Date":label,"Measurement":measurement,"Value":len(vals) if vals else None,"Unit":unit})
    return out

def save_template(student_id,name,config):
    ensure_templates_table()
    with connect() as db: db.execute("INSERT INTO report_templates(student_id,name,config_json) VALUES(?,?,?) ON CONFLICT(student_id,name) DO UPDATE SET config_json=excluded.config_json,updated_at=CURRENT_TIMESTAMP",(student_id,name,json.dumps(config)))

def load_templates(student_id):
    ensure_templates_table()
    with connect() as db: return [(r[0],json.loads(r[1])) for r in db.execute("SELECT name,config_json FROM report_templates WHERE student_id=? ORDER BY name",(student_id,))]

def make_pdf(student, start, end, sections, remarks=(), title="IEP Goal Progress Report"):
    """Build a print-ready report with compact charts and supporting tables."""
    from reportlab.lib import colors
    bio=BytesIO(); c=canvas.Canvas(bio,pagesize=letter); w,h=letter; y=h-48; page=1
    def newpage():
        nonlocal y,page
        c.setFillColor(colors.HexColor("#53657d")); c.setFont("Helvetica",8); c.drawRightString(w-42,25,f"Page {page}"); c.showPage(); page+=1; y=h-48
    def line(txt,size=10,bold=False):
        nonlocal y
        if y<55: newpage()
        c.setFillColor(colors.HexColor("#183153") if bold else colors.HexColor("#303b4b")); c.setFont("Helvetica-Bold" if bold else "Helvetica",size); c.drawString(42,y,str(txt)[:105]); y-=size+7
    line(title,20,True); line(f"Student: {student}    Reporting dates: {start} to {end}",10); y-=7
    observed=sum(len(s.get("data",[])) for s in sections)
    line("Progress summary",13,True)
    if not observed: line("No observations were recorded in this reporting period.")
    for sec in sections:
        by_measure={}
        for item in sec.get("data",[]):
            if isinstance(item.get("Value"),(int,float)): by_measure.setdefault(item.get("Measurement","Measure"),[]).append(float(item["Value"]))
        for measure,values in by_measure.items():
            change=values[-1]-values[0]
            direction="increased" if change>0 else "decreased" if change<0 else "remained steady"
            line(f"{measure}: {values[0]:.1f} to {values[-1]:.1f}; {direction} by {abs(change):.1f} across {len(values)} observations.",9)
    for sec in sections:
        if sec.get("data") and y<235: newpage()
        line(sec.get("title","Progress"),14,True)
        data=sec.get("data",[])
        if data and sec.get("chart")!="Table":
            x0=72; chart_w=w-125; chart_h=78; y0=y-chart_h-8
            vals=[float(r["Value"]) for r in data if isinstance(r.get("Value"),(int,float))]
            maxv=max(vals+[1]); c.setStrokeColor(colors.HexColor("#d7dee8")); c.line(x0,y0,x0+chart_w,y0)
            series=sorted({r.get("Measurement","") for r in data}); palette=["#2456a6","#188675","#cb7b24","#7448a8"]
            dates=sorted({r.get("Date","") for r in data}); dx=chart_w/max(1,len(dates)-1)
            for si,name in enumerate(series):
                points=[r for r in data if r.get("Measurement")==name]; points.sort(key=lambda r:r.get("Date","")); c.setStrokeColor(colors.HexColor(palette[si%len(palette)])); c.setFillColor(colors.HexColor(palette[si%len(palette)])); c.setLineWidth(1.8)
                prior=None
                for r in points:
                    if not isinstance(r.get("Value"),(int,float)): prior=None; continue
                    x=x0+dates.index(r["Date"])*dx; yy=y0+chart_h*float(r["Value"])/maxv
                    if prior: c.line(prior[0],prior[1],x,yy)
                    c.circle(x,yy,2.5,stroke=0,fill=1); prior=(x,yy)
                c.setFont("Helvetica",8); c.drawString(x0+si*145,y0-14,name[:25])
            c.setFillColor(colors.HexColor("#53657d")); c.setFont("Helvetica",7)
            for i,d in enumerate(dates): c.drawCentredString(x0+i*dx,y0-27,d[-5:])
            y=y0-40
        if data:
            if y<100: newpage()
            c.setFillColor(colors.HexColor("#eaf0f7")); c.rect(42,y-3,w-84,16,stroke=0,fill=1); c.setFillColor(colors.HexColor("#183153")); c.setFont("Helvetica-Bold",8); c.drawString(47,y+2,"Date"); c.drawString(135,y+2,"Measurement"); c.drawRightString(w-48,y+2,"Value"); y-=18
            c.setFont("Helvetica",8)
            for item in data:
                if y<55: newpage()
                value=item.get("Value"); shown="Not observed" if value is None else f"{value:.1f} {item.get('Unit','')}" if isinstance(value,(int,float)) else str(value)
                c.setFillColor(colors.HexColor("#303b4b")); c.drawString(47,y,str(item.get("Date",""))[:20]); c.drawString(135,y,str(item.get("Measurement",""))[:44]); c.drawRightString(w-48,y,str(shown)[:25]); y-=13
        y-=6
    if remarks:
        line("Daily remarks",14,True)
        for r in remarks: line(f"{r.get('Date','')} {r.get('Activity','')}: {r.get('Remark','')}")
    if page==1: c.setFont("Helvetica",8); c.drawRightString(w-42,25,"Page 1")
    c.save(); return bio.getvalue()
