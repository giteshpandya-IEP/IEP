from datetime import date, datetime, timedelta
from urllib.parse import quote
from io import BytesIO
import os
import pandas as pd
import plotly.express as px
import streamlit as st
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas
from iep_app.db import init_db, rows, execute
from iep_app.tracker import FIELDS, GOALS, PAPER_SCHEDULE, parse_workbook, validate_rows, weighted_rate

st.set_page_config(page_title="IEP Progress Studio", page_icon="📈", layout="wide")
init_db()
# Simple login gate for NAS/Tailscale access. Set APP_PASSWORD in docker-compose/.env.
_pw=os.environ.get("APP_PASSWORD","") or (st.secrets.get("APP_PASSWORD","") if hasattr(st,"secrets") else "")
if _pw and not st.session_state.get("authed"):
    st.title("IEP Progress Studio - Login")
    entered=st.text_input("Password",type="password")
    if st.button("Login"):
        if entered==_pw: st.session_state.authed=True; st.rerun()
        else: st.error("Wrong password")
    st.stop()

TRACKER_GOAL_DEFS=[
 ("Behavior","Behavior goal (daily tracker) - successful opportunities S out of total T"),
 ("Adaptive","Adaptive goal (daily tracker) - successful opportunities S out of total T"),
 ("SEL","SEL goal (daily tracker) - successful opportunities S out of total T"),
]
def ensure_tracker_goals(student_id):
    """Create the 3 tracker goals once for a student who has tracker data."""
    if not rows("SELECT 1 FROM tracker_rows WHERE student_id=? LIMIT 1",(student_id,)): return 0
    created=0
    for area,desc in TRACKER_GOAL_DEFS:
        if not rows("SELECT 1 FROM goals WHERE student_id=? AND area=?",(student_id,area)):
            execute("INSERT INTO goals(student_id,area,description,metric,target,unit) VALUES(?,?,?,?,?,?)",
                    (student_id,area,desc,"Weighted rate sum(S)/sum(T)",80,"%")); created+=1
    return created

st.markdown("""<style>
.block-container{padding-top:.65rem;max-width:1440px} [data-testid="stMetric"]{background:#f5f7fb;border:1px solid #e6eaf1;padding:16px;border-radius:14px}
section[data-testid="stSidebar"]{display:none} div[data-testid="stRadio"]>div{gap:8px} div[data-testid="stRadio"] label{background:#eef2f8;border:1px solid #d7deea;border-radius:12px;padding:10px 16px;font-weight:700}.stButton>button{min-height:52px;font-size:1rem;font-weight:700;border-radius:12px;border:1px solid #d7deea;background:#f3f5f8;color:#17233b} .stButton>button[kind="primary"]{background:#2456a6;color:white;border-color:#2456a6} .eyebrow{color:#61708a;font-size:.76rem;font-weight:700;letter-spacing:.1em;text-transform:uppercase}
button[data-baseweb="tab"]{padding:16px 26px !important} button[data-baseweb="tab"] p{font-size:1.25rem !important;font-weight:800 !important;color:#40506b} button[data-baseweb="tab"][aria-selected="true"]{background:#e8effc;border-radius:12px 12px 0 0} button[data-baseweb="tab"][aria-selected="true"] p{color:#174ea6 !important}
</style>""", unsafe_allow_html=True)
st.markdown('<div class="eyebrow">STUDENT SERVICES · PROGRESS MONITORING</div>',unsafe_allow_html=True)
st.title("IEP Progress Studio")
st.caption("A local workspace for goals, observations, behavior, and progress reporting.")

execute("UPDATE students SET name='LI' WHERE name='LA'")
for _n in ("EH","LI","NJP","TEST"):
    if not rows("SELECT 1 FROM students WHERE name=?",(_n,)): execute("INSERT INTO students(name,grade) VALUES(?,?)",(_n,"Test"))
students=rows("SELECT * FROM students ORDER BY name")
if not students:
    st.info("No students yet. Add a synthetic demo set from the development workspace with `python scripts/init_synthetic_demo.py`, or add a student in Students.")
student_map={s['name']:s for s in students}
if "page" not in st.session_state or st.session_state.page not in ["Home","Add Data","IEP Reports","Daily Reports","Students","Teacher Input"]: st.session_state.page="Home"
nav_cols=st.columns([1,1,1,1,1,1,1.2])
for col,label in zip(nav_cols,["Home","Add Data","IEP Reports","Daily Reports","Students","Teacher Input"]):
    col.button(label,use_container_width=True,type="primary" if st.session_state.page==label else "secondary",on_click=lambda t=label: st.session_state.update(page=t))
page=st.session_state.page
with nav_cols[6]:
    _opts=list(student_map)
    selected_name=st.selectbox("Working on student",_opts,label_visibility="collapsed") if students and page not in ("Home","IEP Reports","Daily Reports") else (list(student_map)[0] if students else None)
st.divider()
active=student_map.get(selected_name) if selected_name else None
if active: ensure_tracker_goals(active['id'])
PAGE_ALIAS={"Add Data":"Paste data","Teacher Input":"Teacher quick input"}
page=PAGE_ALIAS.get(page,page)
if page in ("IEP Reports","Daily Reports"): st.session_state.report_section="Daily Chart / ABC Report" if page=="Daily Reports" else "IEP Report"; page="Reports"


if page=="Home":
    c1,c2,c3=st.columns(3)
    c1.metric("Active students",len(students)); c2.metric("Teachers",len(rows("SELECT DISTINCT teacher_email FROM student_teachers")) or 9); c3.metric("IEP goals",len(rows("SELECT * FROM goals")))
    st.subheader("What would you like to do?")
    cols=st.columns(2)
    actions=[("Add Data","Add Data","Upload PDF, Excel or paste data"),("View Reports","IEP Reports","Review student progress"),("Manage Students","Students","Students, goals and services"),("Teacher Input","Teacher Input","Responses and reminders")]
    for i,(label,target,desc) in enumerate(actions):
        with cols[i%2]:
            st.button(f"{label}\n{desc}",key=f"home_{target}",use_container_width=True,type="primary" if i==0 else "secondary",on_click=lambda t=target: st.session_state.update(page=t))
    st.markdown("#### Needs your attention")
    st.write("Documents awaiting verification — status not tracked yet")
    st.write("Pending teacher responses — open Teacher Input")
    st.write("Backup status — not tracked yet")
elif page=="Dashboard":
    st.subheader("Overview")
    all_obs=rows("SELECT * FROM observations")
    goals=rows("SELECT g.*,s.name student FROM goals g JOIN students s ON s.id=g.student_id")
    c1,c2,c3,c4=st.columns(4)
    c1.metric("Students",len(students)); c2.metric("Active goals",len(goals)); c3.metric("Observations",len(all_obs)); from datetime import timedelta as _td
    c4.metric("Recorded last 7 days",sum(o['observed_on']>=(date.today()-_td(days=6)).isoformat() for o in all_obs))
    left,right=st.columns([1.5,1])
    with left:
        st.markdown("#### Goal progress snapshot")
        data=[]
        for g in goals:
            obs=rows("SELECT value FROM observations WHERE goal_id=? ORDER BY observed_on DESC LIMIT 5",(g['id'],))
            latest=round(sum(x['value'] for x in obs)/len(obs),1) if obs else 0
            data.append({"Student":g['student'],"Goal":g['area'],"Recent average":latest,"Target":g['target'],"Unit":g['unit']})
        if data:
            d=pd.DataFrame(data); fig=px.bar(d,x="Recent average",y="Goal",color="Student",orientation="h",hover_data=["Target","Unit"],barmode="group",color_discrete_sequence=["#4767d5","#29a58c","#df9250"]); fig.update_layout(height=350,margin=dict(l=10,r=10,t=10,b=10)); st.plotly_chart(fig,use_container_width=True)
    with right:
        st.markdown("#### Recent observations")
        recent=rows("SELECT s.name student,o.observed_on,g.area,o.value,g.unit,o.setting FROM observations o JOIN students s ON s.id=o.student_id LEFT JOIN goals g ON g.id=o.goal_id ORDER BY o.observed_on DESC,o.id DESC LIMIT 8")
        st.dataframe(pd.DataFrame(recent).rename(columns={"observed_on":"Date","student":"Student","area":"Goal","value":"Value","unit":"Unit","setting":"Setting"}),hide_index=True,use_container_width=True)
        st.markdown("#### Quick actions")
        a,b=st.columns(2)
        a.button("＋ Add observation",use_container_width=True,on_click=lambda: st.session_state.update(page="Data entry"))
        b.button("View reports",use_container_width=True,on_click=lambda: st.session_state.update(page="Reports"))
elif page=="Students":
    st.subheader("👥 Students - add, delete, blank profiles")


    if st.button("⬇ Load real caseload: 18 students · 9 teachers · 66 goals",use_container_width=True):
        import json,os,sqlite3
        from iep_app.db import DB_PATH
        data=json.load(open(os.path.join(os.path.dirname(__file__),"caseload.json")))
        db=sqlite3.connect(DB_PATH,timeout=30); cur=db.cursor()
        for teacher,goals in data['teachers'].items():
            for g in goals:
                cur.execute("SELECT id FROM students WHERE name=?",(g['initials'],)); r=cur.fetchone()
                if r: sid=r[0]
                else:
                    cur.execute("INSERT INTO students(name,grade,case_manager,meeting_date,notes) VALUES(?,?,?,?,?)",(g['initials'],"","","","Teacher app: "+data['links'][teacher])); sid=cur.lastrowid
                cur.execute("UPDATE students SET notes=? WHERE id=?",("Teacher app: "+data['links'][teacher],sid))
                cur.execute("INSERT OR REPLACE INTO student_teachers(student_id,teacher_name,teacher_email,role) VALUES(?,?,?,?)",(sid,"Ms. "+teacher,data['emails'][teacher],"Gen ed"))
                cur.execute("INSERT INTO student_features(student_id,feature,enabled) VALUES(?,?,1) ON CONFLICT(student_id,feature) DO UPDATE SET enabled=1",(sid,"Teacher Input"))
                cur.execute("SELECT id FROM goals WHERE student_id=? AND area=? AND description=?",(sid,g['area'],g['full_goal']))
                if not cur.fetchone():
                    cur.execute("INSERT INTO goals(student_id,area,description,metric,target,unit) VALUES(?,?,?,?,?,?)",(sid,g['area'],g['full_goal']," / ".join(g['options']),80,"% / trials"))
        db.commit(); db.close()
        st.success("Loaded 18 students, 9 teachers, 66 goals."); st.rerun()

    if st.button("Clean demo profiles (keep 18 real + NJP data)",use_container_width=True):
        import sqlite3
        from iep_app.db import DB_PATH
        db=sqlite3.connect(DB_PATH,timeout=30); cur=db.cursor()
        cur.execute("SELECT id,name FROM students WHERE notes LIKE '%Fictional demo%' OR name IN ('Avery Chen','Miles Rivera','Noah Brooks')")
        ids=[r[0] for r in cur.fetchall()]
        for sid in ids:
            for tbl in ["tracker_rows","teacher_inputs","sdi_rows","abc_rows","observations","goals","student_teachers","student_features"]:
                try: cur.execute(f"DELETE FROM {tbl} WHERE student_id=?",(sid,))
                except Exception: pass
            cur.execute("DELETE FROM students WHERE id=?",(sid,))
        db.commit(); db.close(); st.success(f"Deleted {len(ids)} demo profiles."); st.rerun()

    if st.button("2) Add LA + turn ON Daily Chart for LI, NJP, EH",use_container_width=True):
        import sqlite3
        from iep_app.db import DB_PATH
        db=sqlite3.connect(DB_PATH,timeout=30); cur=db.cursor()
        cur.execute("SELECT id FROM students WHERE name='LI'"); r=cur.fetchone()
        if r: la=r[0]
        else:
            cur.execute("INSERT INTO students(name,grade,case_manager,meeting_date,notes) VALUES('LI','','','','New student SDI/ABC')"); la=cur.lastrowid
        for f in ["Daily Chart","SDI Minutes","Daily ABC"]:
            cur.execute("INSERT INTO student_features(student_id,feature,enabled) VALUES(?,?,1) ON CONFLICT(student_id,feature) DO UPDATE SET enabled=1",(la,f))
        cur.execute("SELECT id FROM students WHERE name IN ('EH','NJP') OR name LIKE '%Jude%' OR name='NJP'")
        for (sid,) in cur.fetchall():
            cur.execute("INSERT INTO student_features(student_id,feature,enabled) VALUES(?, 'Daily Chart',1) ON CONFLICT(student_id,feature) DO UPDATE SET enabled=1",(sid,))
        db.commit(); db.close(); st.success("LA and NJP features ON."); st.rerun()

    if st.button("1) Merge NJP into one student",use_container_width=True):
        import sqlite3
        from iep_app.db import DB_PATH
        db=sqlite3.connect(DB_PATH,timeout=30); cur=db.cursor()
        cur.execute("SELECT id,name FROM students WHERE name LIKE '%Jude%' OR name='NJP' ORDER BY id"); profs=cur.fetchall()
        if len(profs)>1:
            keep=profs[0][0]
            for sid,_ in profs[1:]:
                for tbl in ["tracker_rows","teacher_inputs","sdi_rows","abc_rows","observations"]:
                    try: cur.execute(f"UPDATE {tbl} SET student_id=? WHERE student_id=?",(keep,sid))
                    except Exception: pass
                for tbl in ["goals","student_teachers","student_features"]:
                    try: cur.execute(f"DELETE FROM {tbl} WHERE student_id=?",(sid,))
                    except Exception: pass
                cur.execute("DELETE FROM students WHERE id=?",(sid,))
            cur.execute("UPDATE students SET name='NJP' WHERE id=?",(keep,))
            db.commit(); st.success("NJP merged into one profile, data kept.")
        else:
            if profs: cur.execute("UPDATE students SET name='NJP' WHERE id=?",(profs[0][0],)); db.commit()
            st.success("NJP already one profile.")
        db.close(); st.rerun()

    if st.button("Load SAMPLE EH+LI data (synthetic, for viewing reports)",use_container_width=True):
        import sqlite3
        from iep_app.db import DB_PATH
        db=sqlite3.connect(DB_PATH,timeout=30); cur=db.cursor()
        for name,vals in [("EH",[(8,10,7),(9,9,8),(7,8,9),(10,11,9),(11,12,10)]),("LI",[(2,1,0),(3,2,1),(3,2,2),(4,3,3),(4,4,3)])]:
            cur.execute("SELECT id FROM students WHERE name=?",(name,)); sid=cur.fetchone()[0]
            cur.execute("DELETE FROM tracker_rows WHERE student_id=? AND source_type='SAMPLE'",(sid,))
            for i,(b,a,sel) in enumerate(vals):
                cur.execute("INSERT INTO tracker_rows(student_id,record_date,weekday,time_label,activity,behavior_s,behavior_t,adaptive_s,adaptive_t,sel_s,sel_t,elopement,noncompliance,para_level,stayed,notes,source_type,review_status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (sid,f"2026-12-{14+i}","","","SAMPLE",b,12,a,12,sel,12,0,max(0,3-i),"2","Y","SAMPLE synthetic data","SAMPLE","Sample"))
        db.commit(); db.close(); st.success("Sample EH+LI loaded. Daily Reports Dec 14-18 2026."); st.rerun()
    st.markdown("#### Student directory")
    search=st.text_input("Search student initials or teacher",key="student_search")
    shown=[stu for stu in students if search.lower() in stu['name'].lower()]
    for i in range(0,len(shown),3):
        cols=st.columns(3)
        for col,stu in zip(cols,shown[i:i+3]):
            links=rows("SELECT teacher_name FROM student_teachers WHERE student_id=?",(stu['id'],))
            teacher=links[0]['teacher_name'] if links else ""
            feats=[r['feature'] for r in rows("SELECT feature FROM student_features WHERE student_id=? AND enabled=1",(stu['id'],))]
            label=f"{stu['name']}\n{stu['grade'] or ''} {teacher} {' | '.join(feats)}"
            if col.button(label,key=f"dir_{stu['id']}",use_container_width=True):
                st.session_state.selected_student_name=stu['name']; st.rerun()
    st.caption("Tap student, then use Active student on left if needed. Archive instead of delete when possible.")
    st.markdown("#### Quick add student + teacher")
    with st.form("quick_add"):
        qa_name=st.text_input("Student initials/code (example KH)")
        qa_grade=st.text_input("Grade")
        qa_teacher=st.text_input("Gen ed teacher (Ms. LastName)")
        qa_email=st.text_input("Teacher school email")
        qa_app=st.text_input("Teacher Power App link (future, optional)")
        if st.form_submit_button("➕ Add student"):
            if qa_name.strip():
                sid=execute("INSERT INTO students(name,grade,case_manager,meeting_date,notes) VALUES(?,?,?,?,?)",(qa_name.strip(),qa_grade,"","","Teacher app: "+qa_app))
                if qa_email.strip(): execute("INSERT OR REPLACE INTO student_teachers(student_id,teacher_name,teacher_email,role) VALUES(?,?,?,?)",(sid,qa_teacher,qa_email.strip(),"Gen ed"))
                st.success(f"Added {qa_name}. Now turn features ON below."); st.rerun()
            else: st.error("Type student initials/code.")
    if active:
        st.markdown("#### Move student to another teacher")
        links=rows("SELECT * FROM student_teachers WHERE student_id=?",(active['id'],))
        if links: st.dataframe(pd.DataFrame(links)[["teacher_name","teacher_email","role"]],hide_index=True,use_container_width=True)
        with st.form("move_teacher"):
            mt_name=st.text_input("New teacher (Ms. LastName)"); mt_email=st.text_input("New teacher email"); mt_app=st.text_input("New teacher app link")
            if st.form_submit_button("Move to this teacher"):
                execute("DELETE FROM student_teachers WHERE student_id=? AND role='Gen ed'",(active['id'],))
                if mt_email.strip(): execute("INSERT INTO student_teachers(student_id,teacher_name,teacher_email,role) VALUES(?,?,?,?)",(active['id'],mt_name,mt_email.strip(),"Gen ed"))
                execute("UPDATE students SET notes=? WHERE id=?",("Teacher app: "+mt_app,active['id']))
                st.success("Teacher moved. Send new teacher her app link Jan cycle."); st.rerun()
    st.markdown("#### Student features ON/OFF (only students who need it)")
    st.caption("Example: only 2 students Daily Chart ON. Others OFF, no confusion.")
    if active:
        feats=["Daily Chart","SDI Minutes","Daily ABC","Teacher Input","Parent Share"]
        cols=st.columns(len(feats))
        for i,f in enumerate(feats):
            cur=rows("SELECT enabled FROM student_features WHERE student_id=? AND feature=?",(active['id'],f))
            val=bool(cur[0]['enabled']) if cur else False
            new=cols[i].toggle(f,val,key=f"feat_{active['id']}_{f}")
            if new!=val:
                execute("INSERT INTO student_features(student_id,feature,enabled) VALUES(?,?,?) ON CONFLICT(student_id,feature) DO UPDATE SET enabled=excluded.enabled",(active['id'],f,int(new))); st.rerun()
    if students:
        with st.expander("Rename a student profile"):
            pick=st.selectbox("Profile to rename",[s['name'] for s in students],key="rename_pick")
            new_name=st.text_input("New name",value=pick,key="rename_new")
            if st.button("Rename profile") and new_name.strip():
                target=[s for s in students if s['name']==pick][0]
                execute("UPDATE students SET name=? WHERE id=?",(new_name.strip(),target['id']))
                st.success(f"Renamed to {new_name.strip()}. Select it in Active student (left sidebar)."); st.rerun()


        with st.expander("Delete one profile (demo Avery Chen etc.)"):
            del_pick=st.selectbox("Profile to delete",[s['name'] for s in students],key="del_pick")
            del_confirm=st.text_input("Type DELETE PROFILE",key="del_confirm")
            if st.button("Delete this profile") and del_confirm=="DELETE PROFILE":
                did=[s for s in students if s['name']==del_pick][0]['id']
                for tbl in ["tracker_rows","teacher_inputs","sdi_rows","abc_rows","observations","goals","student_teachers"]:
                    try: execute(f"DELETE FROM {tbl} WHERE student_id=?",(did,))
                    except Exception: pass
                execute("DELETE FROM students WHERE id=?",(did,)); st.success(f"Deleted {del_pick}."); st.rerun()
        with st.expander("Blank student roster (initials only)"):
            st.write("Create blank profiles, then upload/paste each student's data.")
            initials=["KH","KD","EZ","EH","RB","MA","NV","CN","NP","AU","MM","ZD","KC","SF","TH","TC","AV","HK"]
            if st.button("Create blank profiles for 18 students"):
                made=0
                for ini in initials:
                    if not rows("SELECT 1 FROM students WHERE name=?",(ini,)):
                        execute("INSERT INTO students(name,grade,case_manager,meeting_date,notes) VALUES(?,?,?,?,?)",(ini,"","","","Blank profile - add goals/data")); made+=1
                st.success(f"Created {made} blank profiles."); st.rerun()
        with st.expander("Cleanup: keep only NJP data"):
            st.error("Deletes demo/other student data. Keep profile with NJP tracker rows. Backup first: copy data/progress.db.")
            keep=st.selectbox("Keep this profile (NJP)",[s['name'] for s in students],key="keep_profile")
            confirm=st.text_input("Type DELETE OTHER DATA to confirm",key="cleanup_confirm")
            if st.button("Delete all other student data") and confirm=="DELETE OTHER DATA":
                kid=[s for s in students if s['name']==keep][0]['id']
                for tbl in ["tracker_rows","teacher_inputs","sdi_rows","abc_rows","observations","goals","student_teachers"]:
                    try: execute(f"DELETE FROM {tbl} WHERE student_id<>?",(kid,))
                    except Exception: pass
                execute("DELETE FROM students WHERE id<>?",(kid,))
                st.success(f"Kept only {keep}. Other data deleted."); st.rerun()
    if active:
        st.markdown("#### Selected profile")
        x,y,z=st.columns(3); x.metric("Grade",active['grade'] or "—"); y.metric("Case manager",active['case_manager'] or "—"); z.metric("IEP meeting",active['meeting_date'] or "—")
        st.text_area("Profile notes",active['notes'],disabled=True)
elif page=="Goals":
    st.subheader("Goal management")
    if active:
        gs=rows("SELECT * FROM goals WHERE student_id=? ORDER BY area",(active['id'],))
        if gs: st.dataframe(pd.DataFrame(gs)[["area","description","metric","target","unit"]].rename(columns={"area":"Area","description":"Goal","metric":"Measure","target":"Target","unit":"Unit"}),hide_index=True,use_container_width=True)
        trows=rows("SELECT * FROM tracker_rows WHERE student_id=? ORDER BY record_date",(active['id'],))
        if trows:
            st.markdown("#### Tracker goal progress (imported daily data)")
            prog=[]
            for goal,skey,tkey in GOALS:
                ts,tt,rate=weighted_rate(trows,skey,tkey)
                prog.append({"Goal":goal,"Successes (S)":ts,"Opportunities (T)":tt,"Weighted rate %":round(rate*100,1) if rate is not None else None,"Target %":80,"Data":f"{trows[0]['record_date']} to {trows[-1]['record_date']} ({len(trows)} block rows)"})
            st.dataframe(pd.DataFrame(prog),hide_index=True,use_container_width=True)
            st.info("How to read this: S = successful chances. T = total chances seen. Rate = S divided by T. Target 80% means 4 successful out of every 5 chances. Blank on paper = not observed (not a failure), so only complete S/T pairs count. Small T (like 3) = very little data - do not judge progress yet.")
        with st.expander("＋ Add goal"):
            with st.form("add_goal"):
                area=st.selectbox("Area",["Academic","Communication","Behavior","Social","Independence","Other"]); desc=st.text_area("Goal description"); metric=st.text_input("Measurement method", "Percent of opportunities"); target=st.number_input("Target",min_value=0.0,value=80.0); unit=st.text_input("Unit", "%"); ok=st.form_submit_button("Save goal")
            if ok and desc.strip(): execute("INSERT INTO goals(student_id,area,description,metric,target,unit) VALUES(?,?,?,?,?,?)",(active['id'],area,desc,metric,target,unit)); st.success("Goal saved."); st.rerun()
    else: st.info("Add a student to manage goals.")
elif page=="Data entry":
    st.subheader("Record an observation")
    if active:
        gs=rows("SELECT * FROM goals WHERE student_id=? ORDER BY area",(active['id'],)); goalmap={f"{g['area']} · {g['description'][:55]}":g for g in gs}
        with st.form("observation"):
            gname=st.selectbox("IEP goal",list(goalmap)) if goalmap else None
            a,b,c=st.columns(3); observed=a.date_input("Date",date.today()); value=b.number_input("Observed value",min_value=0.0,value=0.0); setting=c.selectbox("Setting",["Classroom","Resource room","Community","Home","Other"])
            a,b,c=st.columns(3); period=a.selectbox("Time of day",["AM","Midday","PM","All day"]); para=b.selectbox("Paraprofessional support",["Independent","Visual cue","Verbal prompt","Modeling","Direct support"]); supervisor=c.text_input("Supervisor / observer")
            a,b=st.columns(2); elopement=a.number_input("Elopement incidents",min_value=0,step=1); noncomp=b.number_input("Non-compliance incidents",min_value=0,step=1)
            behavior=st.text_input("Behavior / context"); notes=st.text_area("Notes"); ok=st.form_submit_button("Save observation",type="primary")
        if ok:
            execute("INSERT INTO observations(student_id,goal_id,observed_on,value,setting,period,behavior,elopement,noncompliance,para_level,supervisor,notes) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",(active['id'],goalmap[gname]['id'] if gname else None,observed.isoformat(),value,setting,period,behavior,int(elopement),int(noncomp),para,supervisor,notes)); st.success("Observation saved."); st.rerun()
        st.markdown("#### Recent records")
        data=rows("SELECT o.observed_on,g.area,o.value,o.setting,o.period,o.elopement,o.noncompliance,o.para_level,o.supervisor FROM observations o LEFT JOIN goals g ON g.id=o.goal_id WHERE o.student_id=? ORDER BY o.observed_on DESC,o.id DESC LIMIT 20",(active['id'],))
        st.dataframe(pd.DataFrame(data),hide_index=True,use_container_width=True)
    else: st.info("Add a student to enter observations.")
elif page=="Graphs & analysis":
    st.subheader("Progress graphs & analysis")
    if active:
        trows=rows("SELECT * FROM tracker_rows WHERE student_id=? ORDER BY record_date,source_row,id",(active['id'],))
        if trows:
            st.markdown(f"#### Imported tracker data for {active['name']} ({len(trows)} rows, {trows[0]['record_date']} to {trows[-1]['record_date']})")
            gsum=[]
            for goal,s_key,t_key in GOALS:
                ts,tt,rate=weighted_rate(trows,s_key,t_key)
                gsum.append({"Goal":goal,"Successes (S)":ts,"Opportunities (T)":tt,"Weighted rate %":round(rate*100,1) if rate is not None else None,"Target %":80})
            st.dataframe(pd.DataFrame(gsum),hide_index=True,use_container_width=True)
            st.caption("Blank S/T on paper = unobserved, never counted as zero. Only complete S/T pairs are in the rate. Full detail: Tracker charts page.")
            bip={}
            for r in trows:
                d=bip.setdefault(r['record_date'],{"Date":r['record_date'],"Elopement":0,"Non-compliance":0})
                if r['elopement'] is not None: d["Elopement"]+=r['elopement']
                if r['noncompliance'] is not None: d["Non-compliance"]+=r['noncompliance']
            st.plotly_chart(px.bar(pd.DataFrame(list(bip.values())),x="Date",y=["Elopement","Non-compliance"],barmode="group",title="BIP counts by day (recorded counts only)"),use_container_width=True)
            para=pd.DataFrame([{"Para level":r['para_level']} for r in trows if r['para_level']])
            if not para.empty:
                st.plotly_chart(px.bar(para.value_counts().rename_axis("Para level").reset_index(name="Blocks"),x="Para level",y="Blocks",title="Para support level (blocks)"),use_container_width=True)
            st.markdown("#### Manual observations")

        gs=rows("SELECT * FROM goals WHERE student_id=? ORDER BY area",(active['id'],)); obs=rows("SELECT o.*,g.area,g.target,g.unit FROM observations o LEFT JOIN goals g ON g.id=o.goal_id WHERE o.student_id=? ORDER BY observed_on",(active['id'],))
        if obs:
            df=pd.DataFrame(obs); df['observed_on']=pd.to_datetime(df['observed_on']); available=[g for g in gs if any(o['goal_id']==g['id'] for o in obs)]
            choice=st.selectbox("Goal",[g['area']+" · "+g['description'][:55] for g in available]) if available else None
            if choice:
                g=available[[g['area']+" · "+g['description'][:55] for g in available].index(choice)]; gd=df[df.goal_id==g['id']].copy(); window=st.radio("View",["Daily","Weekly","Monthly"],horizontal=True); freq={"Daily":"D","Weekly":"W","Monthly":"MS"}[window]
                agg=gd.set_index('observed_on').value.resample(freq).mean().dropna().reset_index()
                fig=px.line(agg,x="observed_on",y="value",markers=True,title=f"{g['area']} · {window.lower()} progress"); fig.add_hline(y=g['target'],line_dash="dash",line_color="#e29c4b",annotation_text=f"Target {g['target']} {g['unit']}"); fig.update_layout(xaxis_title="Date",yaxis_title=f"Value ({g['unit']})",height=400); st.plotly_chart(fig,use_container_width=True)
            st.markdown("#### Compare setting and time of day")
            filt=df[df.area.notna()]; a,b=st.columns(2)
            if not filt.empty:
                f1=px.box(filt,x="setting",y="value",color="area",title="By setting"); a.plotly_chart(f1,use_container_width=True)
                f2=px.box(filt,x="period",y="value",color="area",title="By time of day"); b.plotly_chart(f2,use_container_width=True)
            st.markdown("#### Behavior & independence")
            sums=df.groupby('observed_on')[['elopement','noncompliance']].sum().reset_index(); st.plotly_chart(px.bar(sums,x='observed_on',y=['elopement','noncompliance'],barmode='group',labels={'value':'Incidents','observed_on':'Date'}),use_container_width=True)
            para=df.groupby('para_level').size().reset_index(name='Observations'); st.plotly_chart(px.pie(para,names='para_level',values='Observations',hole=.55,title="Support level distribution"),use_container_width=True)
        else: st.info("No manual observations yet. Imported PDF/Excel tracker data appears on the Tracker charts page (left menu), not here.")
    else: st.info("Add a student to view analysis.")
elif page=="Tracker charts":
    st.subheader("IEP/BIP tracker charts (S/T)")
    st.caption("Rates are weighted: sum(S) / sum(T) over observed opportunities only. Blank = unobserved, never counted as zero or failure. Target 4/5 = 80%.")
    if active:
        span=rows("SELECT MIN(record_date) lo,MAX(record_date) hi,COUNT(*) n FROM tracker_rows WHERE student_id=?",(active['id'],))[0]
        default_range=(date.fromisoformat(span['lo']),date.fromisoformat(span['hi'])) if span['n'] else (date.today()-timedelta(days=27),date.today())
        if span['n']: st.success(f"{span['n']} tracker rows saved for {active['name']} ({span['lo']} to {span['hi']}).")
        rng=st.date_input("Date range",default_range,key=f"tracker_range_{active['id']}_{span['n']}")
        start,end=rng if isinstance(rng,tuple) and len(rng)==2 else (rng,rng)
        trows=rows("SELECT * FROM tracker_rows WHERE student_id=? AND record_date BETWEEN ? AND ? ORDER BY record_date,source_row,id",(active['id'],start.isoformat(),end.isoformat()))
        if not trows:
            st.info("No tracker rows in this range yet. Use Import & review to import a filled Excel tracker or transcribe a scanned PDF page.")
        else:
            summary=[]
            for goal,s_key,t_key in GOALS:
                ts,tt,rate=weighted_rate(trows,s_key,t_key)
                summary.append({"Goal":goal,"Successes (S)":ts,"Opportunities (T)":tt,"Weighted rate":(round(rate*100,1) if rate is not None else None),"Target %":80})
            st.markdown("#### Goal rates (weighted)")
            st.dataframe(pd.DataFrame(summary),hide_index=True,use_container_width=True)
            daily=[]
            for d in sorted({r['record_date'] for r in trows}):
                day=[r for r in trows if r['record_date']==d]
                for goal,s_key,t_key in GOALS:
                    ts,tt,rate=weighted_rate(day,s_key,t_key)
                    if rate is not None: daily.append({"Date":d,"Goal":goal,"Rate %":round(rate*100,1),"S":ts,"T":tt})
            if daily:
                fig=px.line(pd.DataFrame(daily),x="Date",y="Rate %",color="Goal",markers=True,hover_data=["S","T"],title="Daily weighted rate by goal")
                fig.add_hline(y=80,line_dash="dash",line_color="#e29c4b",annotation_text="Target 80%")
                fig.update_layout(height=380,yaxis_range=[0,105]); st.plotly_chart(fig,use_container_width=True)
            a,b=st.columns(2)
            bip_df=pd.DataFrame(trows)
            for col in ["elopement","noncompliance"]: bip_df[col]=pd.to_numeric(bip_df[col],errors="coerce")
            bip=bip_df.groupby("record_date")[["elopement","noncompliance"]].sum(min_count=1).reset_index()
            a.markdown("#### BIP episode counts by day")
            a.plotly_chart(px.bar(bip,x="record_date",y=["elopement","noncompliance"],barmode="group",labels={"value":"Episodes","record_date":"Date"}),use_container_width=True)
            para=pd.DataFrame([r for r in trows if r['para_level']])
            b.markdown("#### Para support level")
            if not para.empty:
                pc=para.groupby("para_level").size().reset_index(name="Blocks")
                b.plotly_chart(px.bar(pc,x="para_level",y="Blocks",title="Blocks by para level (1=direct, 4=teacher only)"),use_container_width=True)
            stayed=[r for r in trows if r['stayed'] in ("Y","N")]
            if stayed:
                yes=sum(r['stayed']=="Y" for r in stayed)
                st.metric("Stayed in area",f"{yes}/{len(stayed)} blocks ({round(yes/len(stayed)*100)}%)")
            st.markdown("#### By activity / setting")
            acts=[]
            for act in sorted({r['activity'] for r in trows if r['activity']}):
                subset=[r for r in trows if r['activity']==act]
                entry={"Activity":act,"Blocks":len(subset)}
                for goal,s_key,t_key in GOALS:
                    ts,tt,rate=weighted_rate(subset,s_key,t_key)
                    entry[f"{goal} S/T"]=f"{ts}/{tt}" if tt else "—"
                    entry[f"{goal} %"]=(round(rate*100) if rate is not None else None)
                acts.append(entry)
            st.dataframe(pd.DataFrame(acts),hide_index=True,use_container_width=True)
            st.markdown("#### Records (with source)")
            show=pd.DataFrame(trows)[["record_date","time_label","activity","behavior_s","behavior_t","adaptive_s","adaptive_t","sel_s","sel_t","elopement","noncompliance","para_level","stayed","notes","source_type","source_file","source_page","review_status"]]
            st.dataframe(show,hide_index=True,use_container_width=True)
    
            xlsx=BytesIO()
            with pd.ExcelWriter(xlsx,engine="openpyxl") as writer:
                pd.DataFrame(summary).to_excel(writer,index=False,sheet_name="Goal summary")
                pd.DataFrame(daily).to_excel(writer,index=False,sheet_name="Daily rates")
                show.to_excel(writer,index=False,sheet_name="Tracker rows")
            st.download_button("Download weekly summary Excel (attach to email)",xlsx.getvalue(),file_name=f"tracker_summary_{start.isoformat()}_to_{end.isoformat()}.xlsx",mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            st.caption("The app does not send email or store email passwords. Download this file and attach it to your school email.")
    else: st.info("Add a student first (Students page). Use initials or a code name until district-approved storage is in place.")

elif page=="Share views":
    st.subheader("📤 Share - make PDF for parent / teacher")
    st.warning("Local app: download PDF, then share through school email/Teams. Do not use public link. Parent sees only own child. Teacher sees only her students/goals when caseload loaded.")
    if active:
        audience=st.radio("Who is this for?",["Parent","Gen ed teacher","Paraeducator","Admin / IEP team","My self-check"],horizontal=True)
        span=rows("SELECT MIN(record_date) lo,MAX(record_date) hi,COUNT(*) n FROM tracker_rows WHERE student_id=?",(active['id'],))[0]
        default=(date.fromisoformat(span['lo']),date.fromisoformat(span['hi'])) if span['n'] else (date.today().replace(day=1),date.today())
        period=st.date_input("Date range",default,key=f"share_range_{active['id']}_{span['n']}"); start,end=period if isinstance(period,tuple) and len(period)==2 else (period,period)
        defaults={"Parent":(True,True,False,True,False,False),"Gen ed teacher":(True,True,True,True,True,False),"Paraeducator":(True,True,True,True,False,True),"Admin / IEP team":(True,True,True,True,True,False),"My self-check":(True,True,True,True,True,True)}[audience]
        st.markdown("#### Choose data points to share")
        c=st.columns(3)
        inc_goals=c[0].checkbox("Goal progress",defaults[0]); inc_chart=c[1].checkbox("Daily chart",defaults[1]); inc_bip=c[2].checkbox("BIP counts",defaults[2])
        inc_remarks=c[0].checkbox("Para remarks",defaults[3]); inc_teacher=c[1].checkbox("Teacher comments",defaults[4]); inc_raw=c[2].checkbox("Raw daily rows",defaults[5])
        if audience=="Parent": inc_raw=False; st.caption("Parent view: plain words, no raw rows, no other students.")
        trows=rows("SELECT * FROM tracker_rows WHERE student_id=? AND record_date BETWEEN ? AND ? ORDER BY record_date,source_row,id",(active['id'],start.isoformat(),end.isoformat()))
        tins=rows("SELECT * FROM teacher_inputs WHERE student_id=? AND observed_on BETWEEN ? AND ? ORDER BY observed_on DESC",(active['id'],start.isoformat(),end.isoformat()))
        gs=rows("SELECT * FROM goals WHERE student_id=? ORDER BY area",(active['id'],))
        st.markdown(f"### {audience} view - {active['name']} - {start} to {end}")
        summary=[]
        for goal,sk,tk in GOALS:
            ts,tt,rate=weighted_rate(trows,sk,tk); summary.append({"Goal":goal,"S":ts,"T":tt,"Rate %":round(rate*100,1) if rate is not None else None,"Target %":80})
        if inc_goals:
            with st.expander("1. Goal progress",expanded=True):
                st.dataframe(pd.DataFrame(summary),hide_index=True,use_container_width=True)
                if gs: st.dataframe(pd.DataFrame(gs)[["area","description","target","unit"]].rename(columns={"area":"Area","description":"Goal","target":"Target","unit":"Unit"}),hide_index=True,use_container_width=True)
                st.caption("Blank = not observed, not failure. Small T = little data, do not judge yet.")
        if inc_chart:
            with st.expander("2. Daily chart",expanded=True):
                daily=[]
                for d in sorted({r['record_date'] for r in trows}):
                    day=[r for r in trows if r['record_date']==d]
                    for goal,sk,tk in GOALS:
                        ts,tt,rate=weighted_rate(day,sk,tk)
                        if rate is not None: daily.append({"Date":d,"Goal":goal,"Rate %":round(rate*100,1),"S":ts,"T":tt})
                if daily:
                    fig=px.line(pd.DataFrame(daily),x="Date",y="Rate %",color="Goal",markers=True,hover_data=["S","T"]); fig.add_hline(y=80,line_dash="dash",annotation_text="Target 80%"); fig.update_layout(height=340,yaxis_range=[0,105]); st.plotly_chart(fig,use_container_width=True)
                else: st.info("No complete daily S/T pairs in this range.")
        if inc_bip:
            with st.expander("3. BIP counts",expanded=True):
                st.write(f"Elopement recorded: {sum(r['elopement'] or 0 for r in trows)} | Non-compliance recorded: {sum(r['noncompliance'] or 0 for r in trows)}")
                st.caption("Blank BIP cell = not recorded, not zero.")
        remarks=[{"Date":r['record_date'],"Time":r['time_label'],"Activity":r['activity'],"Para":r['para_level'],"Stayed":r['stayed'],"Remark":r['notes']} for r in trows if (r['notes'] or '').strip()]
        if inc_remarks:
            with st.expander("4. Para remarks",expanded=False):
                st.dataframe(pd.DataFrame(remarks),hide_index=True,use_container_width=True) if remarks else st.info("No remarks in range.")
        if inc_teacher:
            with st.expander("5. Teacher comments",expanded=False):
                show=[{"Date":r['observed_on'],"Teacher":r['teacher'],"Goal":r['goal_area'],"Answer":r['rating'],"Comment":r['comment']} for r in tins]
                st.dataframe(pd.DataFrame(show),hide_index=True,use_container_width=True) if show else st.info("No teacher input saved yet.")
        if inc_raw:
            with st.expander("6. Raw daily rows",expanded=False):
                st.dataframe(pd.DataFrame(trows),hide_index=True,use_container_width=True) if trows else st.info("No rows.")
        # Tailored PDF
        buf=BytesIO(); cv=canvas.Canvas(buf,pagesize=letter); y=750
        def line(txt,bold=False,size=10):
            global y
            if y<60: cv.showPage(); y=750
            cv.setFont("Helvetica-Bold" if bold else "Helvetica",size); cv.drawString(48,y,str(txt)[:110]); y-=15
        line(f"{audience} Progress View",True,18); line(f"Student: {active['name']}   Period: {start} to {end}"); y-=8
        if inc_goals:
            line("Goal progress",True,13)
            for r in summary: line(f"{r['Goal']}: {r['S']}/{r['T']} = {str(r['Rate %'])+'%' if r['Rate %'] is not None else 'no complete data'} (target 80%)")
            line("Blank = not observed, not failure."); y-=8
        if inc_bip: line("BIP counts",True,13); line(f"Elopement {sum(r['elopement'] or 0 for r in trows)}, non-compliance {sum(r['noncompliance'] or 0 for r in trows)} (blank = not recorded)"); y-=8
        if inc_remarks:
            line("Para remarks",True,13)
            for r in remarks[:40]: line(f"{r['Date']} {r['Activity']}: {r['Remark']}")
            y-=8
        if inc_teacher:
            line("Teacher comments",True,13)
            for r in tins[:40]: line(f"{r['observed_on']} {r['goal_area']}: {r['rating']} | {r['comment'] or ''}")
        cv.save()
        st.download_button(f"Download {audience} PDF",buf.getvalue(),file_name=f"{audience.replace(' ','_').replace('/','')}_{active['name'].replace(' ','_')}_{start}_{end}.pdf",mime="application/pdf")
    else: st.info("Add/select a student first.")

elif page=="SDI tracker":
    st.subheader("🛡️ SDI / ABC - minutes + daily behavior record")
    st.info("Upload Import_rows sheet from L tracker Excel. Blank = not recorded. Prompt 0/1 = success, 2+/N = not yet, — = no opportunity.")
    if active:
        up=st.file_uploader("Upload L tracker Excel",type=["xlsx"],key="sdi_up")
        if up:
            try:
                df=pd.read_excel(up,sheet_name="Import_rows").fillna("")
                st.dataframe(df,hide_index=True,use_container_width=True)
                if st.button("Save SDI rows"):
                    dates=sorted({str(x)[:10] for x in df.get("record_date",[]) if str(x).strip()})
                    for d in dates: execute("DELETE FROM sdi_rows WHERE student_id=? AND record_date=?",(active['id'],d))
                    n=0
                    for _,r in df.iterrows():
                        if not str(r.get("record_date","")).strip(): continue
                        def num(k):
                            try: return float(r.get(k)) if str(r.get(k)).strip()!="" else None
                            except: return None
                        execute("INSERT INTO sdi_rows(student_id,record_date,time_label,activity,service_location,plan_min,actual_sdi_min,staff,transition_prompt,task_min,left_area,two_step_prompt,social_codes,safety_e,safety_a,notes,source_file) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (active['id'],str(r.get("record_date"))[:10],str(r.get("time_label","")),str(r.get("activity","")),str(r.get("service_location","")),num("plan_min"),num("actual_sdi_min"),str(r.get("staff","")),str(r.get("transition_prompt","")),num("task_min"),str(r.get("left_area","")),str(r.get("two_step_prompt","")),str(r.get("social_codes","")),num("safety_e"),num("safety_a"),str(r.get("notes","")),up.name)); n+=1
                    st.success(f"Saved {n} SDI rows."); st.rerun()
            except Exception as e: st.error(f"Could not read Import_rows sheet: {e}")
        rows_sdi=rows("SELECT * FROM sdi_rows WHERE student_id=? ORDER BY record_date,time_label",(active['id'],))
        if rows_sdi:
            df=pd.DataFrame(rows_sdi)
            st.markdown("#### SDI minutes by service")
            st.dataframe(df.groupby("service_location")[["plan_min","actual_sdi_min"]].sum(min_count=1).reset_index(),hide_index=True,use_container_width=True)
            def prompt_rate(col):
                vals=[str(x).strip() for x in df[col] if str(x).strip() not in ("","—","-")]
                succ=sum(v in ("0","1","0.0","1.0") for v in vals); return succ,len(vals),round(succ/len(vals)*100,1) if vals else None
            task=[r for r in rows_sdi if r['task_min'] is not None]
            summary=[{"Goal":"6.1 Transition ≤1 prompt","S":prompt_rate("transition_prompt")[0],"T":prompt_rate("transition_prompt")[1],"Rate %":prompt_rate("transition_prompt")[2]},
                     {"Goal":"6.3 2-step ≤1 prompt","S":prompt_rate("two_step_prompt")[0],"T":prompt_rate("two_step_prompt")[1],"Rate %":prompt_rate("two_step_prompt")[2]},
                     {"Goal":"6.2 Task ≥15 min no leave","S":sum(r['task_min']>=15 and str(r['left_area']).upper()!="L" for r in task),"T":len(task),"Rate %":round(sum(r['task_min']>=15 and str(r['left_area']).upper()!="L" for r in task)/len(task)*100,1) if task else None}]
            st.markdown("#### Goal success (weighted S/T)")
            st.dataframe(pd.DataFrame(summary),hide_index=True,use_container_width=True)
            st.metric("Safety E / A recorded",f"{int(df['safety_e'].fillna(0).sum())} / {int(df['safety_a'].fillna(0).sum())}")
            st.dataframe(df,hide_index=True,use_container_width=True)
        else: st.info("No SDI rows saved yet for active student.")

        st.markdown("#### Daily ABC chart - function of behavior (Mon-Fri)")
        st.caption("Record every episode + calm successful blocks. Function is pattern across many ABCs, not one event.")
        with st.form("abc_form"):
            a_date=st.date_input("ABC date",date.today()); a_time=st.text_input("Time"); a_set=st.text_input("GE activity/setting")
            a_ant=st.text_area("A: Just before - demand/change/peer/task"); a_beh=st.text_area("B: Behavior - E/A/head bang/hit/kick/refusal/other"); a_dur=st.text_input("Duration")
            a_con=st.text_area("C: Immediately after - adult/peer response"); a_gain=st.text_input("What gained/avoided?"); a_out=st.text_input("Outcome/injury/notified")
            a_fun=st.radio("Possible function (team review)",["Unknown","Escape/avoidance","Attention/access","Sensory","Activity/item"],horizontal=True)
            if st.form_submit_button("Save ABC record"):
                execute("INSERT INTO abc_rows(student_id,record_date,time_label,setting,antecedent,behavior,duration,consequence,gained_avoided,outcome,possible_function) VALUES(?,?,?,?,?,?,?,?,?,?,?)",(active['id'],a_date.isoformat(),a_time,a_set,a_ant,a_beh,a_dur,a_con,a_gain,a_out,a_fun)); st.success("ABC saved."); st.rerun()
        abc=rows("SELECT * FROM abc_rows WHERE student_id=? ORDER BY record_date,time_label",(active['id'],))
        if abc:
            adf=pd.DataFrame(abc); st.dataframe(adf,hide_index=True,use_container_width=True)
            st.markdown("#### Function pattern counts")
            st.dataframe(adf.groupby(["possible_function","setting"]).size().reset_index(name="Episodes"),hide_index=True,use_container_width=True)
            st.caption("Compare antecedent + consequence patterns before deciding function. Also record calm blocks with same antecedents.")
    else: st.info("Select/create student profile first (initials/code).")

elif page=="Paste data":
    st.subheader("➕ Add data - paste Excel rows, app saves")
    st.info("Select student in sidebar. Paste Excel rows with header: record_date, activity, behavior_s, behavior_t, adaptive_s, adaptive_t, sel_s, sel_t, elopement, noncompliance, para_level, stayed, notes. Tab or comma separated.")
    if active:

        section=st.radio("Choose section",["IEP Data","Daily Chart / ABC"],horizontal=True,key="add_section")
        st.markdown("### IEP Data" if section=="IEP Data" else "### Daily Chart / ABC")
        st.caption("IEP goals, SDI, teacher input, probes." if section=="IEP Data" else "LI, NJP, EH daily chart and ABC only.")
        st.markdown("#### Upload PDF / Excel file")
        up=st.file_uploader("Daily tracker / SDI / ABC file",type=["pdf","xlsx","csv"],key="daily_up")
        kind=st.radio("This file is",["SDI minutes","Teacher input","Academic probes"] if section=="IEP Data" else ["Daily tracker","Daily Star Chart","Daily ABC"],horizontal=True)
        if up:
            st.success(f"File ready: {up.name} - {kind} for {active['name']}")
            if up.name.lower().endswith(".pdf"):
                try:
                    import pymupdf
                    doc=pymupdf.open(stream=up.getvalue(),filetype="pdf")
                    st.write(f"PDF pages: {len(doc)}")
                    text="\n".join(page.get_text() for page in doc)
                    st.text_area("PDF text preview - check before save",text[:8000],height=220)
                    st.caption("Handwriting PDF: check text, correct in paste box below, then save. App does not guess handwriting.")
                except Exception as e: st.error(f"PDF read error: {e}")
            elif up.name.lower().endswith(".xlsx"):
                try:
                    xls=pd.ExcelFile(up); st.write("Sheets:",xls.sheet_names)
                    sheet=st.selectbox("Sheet",xls.sheet_names); df=pd.read_excel(up,sheet_name=sheet).fillna(""); st.dataframe(df,hide_index=True,use_container_width=True)
                except Exception as e: st.error(str(e))
            st.markdown("#### Check extracted data, then save for report")
            _rows=[]
            try:
                import re
                _txt=text if up.name.lower().endswith(".pdf") else ""
                for _line in _txt.splitlines():
                    _m=re.match(r"(20\d\d-\d\d-\d\d)\s+(.*)",_line.strip())
                    if _m: _rows.append({"record_date":_m.group(1),"activity":_m.group(2),"behavior_s":"","behavior_t":"","adaptive_s":"","adaptive_t":"","sel_s":"","sel_t":"","notes":_m.group(2)})
            except Exception: pass
            import re
            _end=re.search(r"Reporting dates: .*? to (20\d\d-\d\d-\d\d)",_txt)
            _date=_end.group(1) if _end else str(date.today())
            def _pct(name):
                _m=re.search(name+r"[^:]*: ([0-9.]+) to ([0-9.]+)",_txt); return int(round(float(_m.group(2)))) if _m else ""
            _b=_pct("Behavior success"); _a=_pct("Adaptive success"); _sel=_pct("Social emotional success")
            if _b!="" or _sel!="": _rows=[{"record_date":_date,"activity":"Extracted from PDF","behavior_s":_b,"behavior_t":100 if _b!="" else "","adaptive_s":_a,"adaptive_t":100 if _a!="" else "","sel_s":_sel,"sel_t":100 if _sel!="" else "","notes":"Auto-extracted from uploaded PDF"}]
            if not _rows: _rows=[{"record_date":str(date.today()),"activity":"","behavior_s":"","behavior_t":"","adaptive_s":"","adaptive_t":"","sel_s":"","sel_t":"","notes":""}]
            _df=st.data_editor(pd.DataFrame(_rows),hide_index=True,use_container_width=True,num_rows="dynamic",key="extract_editor")
            if st.button("Save checked data for report",type="primary",use_container_width=True):
                _n=0
                for _,r in _df.iterrows():
                    def _iv(k):
                        try: return int(float(r.get(k))) if str(r.get(k)).strip()!="" else None
                        except: return None
                    execute("INSERT INTO tracker_rows(student_id,record_date,weekday,time_label,activity,behavior_s,behavior_t,adaptive_s,adaptive_t,sel_s,sel_t,notes,source_type,review_status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",(active['id'],str(r.get("record_date",""))[:10],"","",str(r.get("activity","")),_iv("behavior_s"),_iv("behavior_t"),_iv("adaptive_s"),_iv("adaptive_t"),_iv("sel_s"),_iv("sel_t"),str(r.get("notes","")),"Upload checked","Verified by user")); _n+=1
                st.success(f"Saved {_n} checked rows. Open Daily Reports.")
            if st.button("Submit uploaded file",type="primary",use_container_width=True):
                execute("INSERT INTO tracker_rows(student_id,record_date,weekday,time_label,activity,notes,source_type,review_status) VALUES(?,?,?,?,?,?,?,?)",(active['id'],str(date.today()),"","",kind,f"Uploaded file: {up.name}","Upload","Needs review"))
                st.success("Submitted. File saved for review. Open Daily Reports to check.")
        st.divider()
        txt=st.text_area("Paste data here",height=260,placeholder="record_date\tactivity\tbehavior_s\tbehavior_t\tadaptive_s\tadaptive_t\tsel_s\tsel_t\tnotes\n2027-01-06\tReading\t3\t5\t2\t5\t4\t5\tGood day")
        if txt.strip():
            from io import StringIO
            sep="\t" if "\t" in txt.splitlines()[0] else ","
            try:
                df=pd.read_csv(StringIO(txt),sep=sep).fillna("")
                st.dataframe(df,hide_index=True,use_container_width=True)
                if st.button("Save pasted data"):
                    n=0
                    for _,r in df.iterrows():
                        def iv(k):
                            try: return int(float(r.get(k))) if str(r.get(k)).strip()!="" else None
                            except: return None
                        execute("INSERT INTO tracker_rows(student_id,record_date,weekday,time_label,activity,behavior_s,behavior_t,adaptive_s,adaptive_t,sel_s,sel_t,elopement,noncompliance,para_level,stayed,notes,source_type,review_status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (active['id'],str(r.get("record_date",""))[:10],str(r.get("activity","")),iv("behavior_s"),iv("behavior_t"),iv("adaptive_s"),iv("adaptive_t"),iv("sel_s"),iv("sel_t"),iv("elopement"),iv("noncompliance"),str(r.get("para_level","")),str(r.get("stayed","")),str(r.get("notes","")),"Paste data","Verified by user")); n+=1
                    st.success(f"Saved {n} rows. Open Tracker charts / Share views."); st.rerun()
            except Exception as e: st.error(f"Paste format error: {e}")
    else: st.info("Select student first.")
elif page=="Reports":
    from iep_app.report_builder import MEASUREMENTS, aggregate, save_template, load_templates, make_pdf
    if active:
        st.markdown("""<style>.block-container{max-width:1280px;padding-top:.45rem;padding-bottom:1.25rem}h1,h2,h3{color:#183153}[data-testid="stMetric"]{padding:10px 14px;border-radius:10px;background:#f4f6f9}button[kind="primary"]{background:#17365d!important;border-color:#17365d!important}</style>""",unsafe_allow_html=True)
        # Resolve the report-specific student before reading date bounds or saved templates.

        execute("UPDATE students SET name='LI' WHERE name='LA'")
        if active['name'] in ("EH","LI","LA"):
            _sid=active['id']
            if not rows("SELECT 1 FROM tracker_rows WHERE student_id=? AND source_type='SAMPLE'",(_sid,)):
                _vals=[(8,10,7),(9,9,8),(7,8,9),(10,11,9),(11,12,10)] if active['name']=="EH" else [(2,1,0),(3,2,1),(3,2,2),(4,3,3),(4,4,3)]
                for i,(b,a,sel) in enumerate(_vals):
                    execute("INSERT INTO tracker_rows(student_id,record_date,weekday,time_label,activity,behavior_s,behavior_t,adaptive_s,adaptive_t,sel_s,sel_t,elopement,noncompliance,para_level,stayed,notes,source_type,review_status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",(_sid,f"2026-12-{14+i}","","","SAMPLE",b,12,a,12,sel,12,0,max(0,3-i),"2","Y","SAMPLE synthetic data","SAMPLE","Sample"))
        selected_report_name=st.session_state.get("report_student_pick",active['name'])
        active=student_map.get(selected_report_name,active)
        span=rows("SELECT MIN(record_date) lo,MAX(record_date) hi FROM tracker_rows WHERE student_id=?",(active['id'],))[0]
        lo=date.fromisoformat(span['lo']) if span['lo'] else date.today().replace(day=1); hi=date.fromisoformat(span['hi']) if span['hi'] else date.today()
        defaults=[{"title":"Progress by measurement","measurements":["Behavior success (%)","Adaptive success (%)","Social emotional success (%)"],"chart":"Line","frequency":"Daily","table":True}]
        saved=load_templates(active['id'])
        def clean_sections(items):
            return [s for s in items if str(s.get('title','')).strip().lower() not in ('new chart','new section') and s.get('measurements')]
        saved=[(n,clean_sections(config)) for n,config in saved]
        saved=[(n,config) for n,config in saved if config]
        names=[n for n,_ in saved]; key=f"report_template_{active['id']}"; select_key=f"template_select_{active['id']}"
        if st.session_state.get("builder_student_id")!=active['id']:
            st.session_state.builder_sections=dict(saved).get(st.session_state.get(key,"Default report"),defaults)
            st.session_state.builder_student_id=active['id']; st.session_state.report_dirty=False
        elif "builder_sections" not in st.session_state: st.session_state.builder_sections=dict(saved).get(st.session_state.get(key,"Default report"),defaults)
        if "report_editing" not in st.session_state: st.session_state.report_editing=False
        if key not in st.session_state: st.session_state[key]=names[0] if names else "Default report"
        if select_key not in st.session_state: st.session_state[select_key]=st.session_state[key]
        with st.container(border=True):
            c1,c2,c3,c4=st.columns([1,1.2,1.7,1])
            _opts=[n for n in student_map if n in ("LI","NJP","EH")] if st.session_state.get("report_section")!="IEP Report" else list(student_map)
            if active['name'] not in _opts: active=student_map[_opts[0]]
            report_name=c1.selectbox("Student",_opts,index=_opts.index(active['name']),key="report_student_pick")
            active=student_map[report_name]
            options=["Default report"]+names; old=st.session_state[key]
            template=c2.selectbox("Report template",options,index=options.index(st.session_state[select_key]) if st.session_state[select_key] in options else 0,key=select_key)
            preset=c3.selectbox("Reporting period",["All available","Custom","This Week","Last Week","Last 30 Days"],key=f"report_preset_{active['id']}")
            today=date.today()
            if preset=="All available": period=(lo,hi)
            elif preset=="This Week": start=today-timedelta(days=today.weekday()); period=(start,start+timedelta(days=6))
            elif preset=="Last Week": end=today-timedelta(days=today.weekday()+1); period=(end-timedelta(days=6),end)
            elif preset=="Last 30 Days": period=(today-timedelta(days=29),today)
            else: period=c3.date_input("Custom dates",(lo,hi),key=f"builder_dates_{active['id']}")
            audience=c4.selectbox("Audience",["IEP team","Family","Teacher","Internal"])
        if template!=old:
            if st.session_state.get("report_dirty"):
                st.warning("Unsaved edits will be replaced. Load this template?")
                a,b=st.columns(2)
                if a.button("Discard edits and load",type="primary"):
                    st.session_state.builder_sections=dict(saved).get(template,defaults); st.session_state[key]=template; st.session_state.report_dirty=False; st.rerun()
                if b.button("Keep editing"): st.session_state[select_key]=old; st.rerun()
            else: st.session_state.builder_sections=dict(saved).get(template,defaults); st.session_state[key]=template; st.rerun()
        start,end=period if isinstance(period,tuple) and len(period)==2 else (period,period)
        data=rows("SELECT * FROM tracker_rows WHERE student_id=? AND record_date BETWEEN ? AND ? ORDER BY record_date,id",(active['id'],start.isoformat(),end.isoformat()))
        if st.session_state.report_editing:
            st.subheader("Customize report")
            sections=st.session_state.builder_sections
            if "editing_chart" in st.session_state:
                idx=st.session_state.editing_chart; sec=sections[idx] if idx is not None else {"title":"New chart","measurements":[],"chart":"Line","frequency":"Daily","table":True}
                title=st.text_input("Chart title",sec.get('title','New chart'),key="edit_title")
                ms=st.multiselect("Measurements",list(MEASUREMENTS),default=sec.get('measurements',[]),key="edit_measurements")
                types=["Line","Grouped bar","Stacked bar","Horizontal bar","Distribution","Table"]
                chart=st.radio("Chart style",types,index=types.index(sec.get('chart','Line')),horizontal=True,key="edit_chart")
                freq=st.radio("Group by",["Daily","Weekly","Monthly"],index=["Daily","Weekly","Monthly"].index(sec.get('frequency','Daily')),horizontal=True,key="edit_frequency")
                table=st.checkbox("Include numerical table",sec.get('table',True),key="edit_table")
                preview=[]
                for m in ms: preview.extend(aggregate(data,m,freq))
                preview=[v for v in preview if v.get('Value') is not None]
                if preview:
                    frame=pd.DataFrame(preview)
                    if chart=="Line": fig=px.line(frame,x="Date",y="Value",color="Measurement",markers=True)
                    elif chart in ("Grouped bar","Stacked bar"): fig=px.bar(frame,x="Date",y="Value",color="Measurement",barmode="stack" if chart=="Stacked bar" else "group")
                    elif chart=="Horizontal bar": fig=px.bar(frame,x="Value",y="Measurement",color="Date",orientation="h")
                    elif chart=="Distribution": fig=px.histogram(frame,x="Value",color="Measurement")
                    if chart!="Table": st.plotly_chart(fig,use_container_width=True)
                    if table: st.dataframe(frame,hide_index=True,use_container_width=True)
                a,b=st.columns(2)
                if a.button("Save chart",type="primary"):
                    item={"title":title,"measurements":ms,"chart":chart,"frequency":freq,"table":table}
                    if idx is None: sections.append(item)
                    else: sections[idx]=item
                    st.session_state.builder_sections=sections; st.session_state.report_dirty=True; st.session_state.pop("editing_chart",None); st.rerun()
                if b.button("Cancel"): st.session_state.pop("editing_chart",None); st.rerun()
            else:
                for i,sec in enumerate(sections):
                    with st.container(border=True):
                        a,b,c,d=st.columns([3,1,.5,.7]); a.write(f"**{sec['title']}** · {sec['chart']} · {len(sec['measurements'])} measurements")
                        if b.button("Edit",key=f"ce{i}"): st.session_state.editing_chart=i; st.rerun()
                        if c.button("↑",key=f"cu{i}") and i: sections[i-1],sections[i]=sections[i],sections[i-1]; st.session_state.report_dirty=True; st.rerun()
                        if d.button("Delete",key=f"cd{i}"): sections.pop(i); st.session_state.report_dirty=True; st.rerun()
                if st.button("＋ Add chart",type="primary"): st.session_state.editing_chart=None; st.rerun()
                with st.form("save_template_compact"):
                    name=st.text_input("Save as student template",placeholder="Quarterly behavior report")
                    if st.form_submit_button("Save template") and name.strip(): save_template(active['id'],name.strip(),sections); st.session_state[key]=name.strip(); st.session_state[select_key]=name.strip(); st.session_state.report_dirty=False; st.success("Template saved.")
                a,b=st.columns(2)
                if a.button("Save & View Report",type="primary"): st.session_state.report_editing=False; st.session_state.report_dirty=False; st.rerun()
                if b.button("Cancel"): st.session_state.report_editing=False; st.rerun()
            st.stop()
        summaries=[]; built=[]
        for sec in st.session_state.builder_sections:
            vals=[]
            for m in sec.get('measurements',[]): vals.extend(aggregate(data,m,sec.get('frequency','Daily')))
            vals=[v for v in vals if v.get('Value') is not None]
            _rename={"EH":{"Behavior success (%)":"Stayed in Spot (%)","Adaptive success (%)":"Safe Body (%)","Social emotional success (%)":"Follow Directions (%)"},"LI":{"Behavior success (%)":"Academic (%)","Adaptive success (%)":"Adaptive (%)","Social emotional success (%)":"Social (%)"}}.get(active['name'],{})
            for v in vals: v['Measurement']=_rename.get(v['Measurement'],v['Measurement'])
            if vals: summaries.append((sec,vals)); built.append({**sec,"data":vals})
        obs_count=sum(len(v) for _,v in summaries)
        if not data or not obs_count:
            st.info("No observations are available for this student and reporting period. Choose a different date range or student.")
            st.stop()
        remarks=[{"Date":r['record_date'],"Activity":r.get('activity',''),"Remark":r.get('notes','')} for r in data if (r.get('notes') or '').strip()]
        _daily=st.session_state.get('report_section')!='IEP Report'
        pdf=make_pdf(active['name'],start,end,built,remarks=remarks,title='Daily Behavior Report' if _daily else 'IEP Goal Progress Report')
        a,b=st.columns([1,1])
        if a.button("Customize Report"): st.session_state.report_editing=True; st.rerun()
        b.download_button("Download PDF",pdf,file_name=f"{active['name']}_{'daily_behavior' if _daily else 'iep_progress'}_{start}_{end}.pdf",mime="application/pdf",type="primary")
        m1,m2,m3=st.columns(3); m1.metric("Days with data",len({r['record_date'] for r in data})); m2.metric("Total observations",obs_count); m3.metric("Coverage",f"{len({r['record_date'] for r in data})} of {(end-start).days+1} days")
        st.markdown("### Progress summary")
        for sec,vals in summaries:
            by_measure={}
            for v in vals: by_measure.setdefault(v.get('Measurement','Measure'),[]).append(v['Value'])
            pieces=[]
            for measure,values in by_measure.items():
                numeric=[float(x) for x in values if isinstance(x,(int,float))]
                pieces.append(f"{measure}: {min(numeric):.1f} to {max(numeric):.1f}" if numeric else measure)
            st.write(f"{sec['title']} — " + "; ".join(pieces))
            st.markdown(f"#### {sec['title']}")
            if vals:
                frame=pd.DataFrame(vals); chart=sec.get('chart','Line')
                if chart=="Line": fig=px.line(frame,x="Date",y="Value",color="Measurement",markers=True)
                elif chart in ("Grouped bar","Stacked bar"): fig=px.bar(frame,x="Date",y="Value",color="Measurement",barmode="stack" if chart=="Stacked bar" else "group")
                elif chart=="Horizontal bar": fig=px.bar(frame,x="Value",y="Measurement",color="Date",orientation="h")
                elif chart=="Distribution": fig=px.histogram(frame,x="Value",color="Measurement")
                if chart!="Table": st.plotly_chart(fig,use_container_width=True)
                if sec.get('table',True) or chart!="Table": st.dataframe(frame,hide_index=True,use_container_width=True)
            else: continue
        remarks=[{"Date":r['record_date'],"Activity":r.get('activity',''),"Remark":r.get('notes','')} for r in data if (r.get('notes') or '').strip()]
        st.markdown("#### Remarks")
        if remarks: st.dataframe(pd.DataFrame(remarks),hide_index=True,use_container_width=True)
        else: st.caption("No remarks recorded.")
    st.stop()
    st.subheader("Reports")
    report_section=st.session_state.get("report_section","IEP Report")
    st.caption("All students, goals, chart, share PDF." if report_section=="IEP Report" else "Only LI, NJP, EH daily chart and ABC.")
    if active:
        gs=rows("SELECT * FROM goals WHERE student_id=? ORDER BY area",(active['id'],))
        span=rows("SELECT MIN(record_date) lo,MAX(record_date) hi,COUNT(*) n FROM tracker_rows WHERE student_id=?",(active['id'],))[0]
        default_period=(date.fromisoformat(span['lo']),date.fromisoformat(span['hi'])) if span['n'] else (date.today().replace(day=1),date.today())
        period=st.date_input("Report date range",default_period,key=f"report_range_{active['id']}_{span['n']}"); start,end=period if isinstance(period,tuple) and len(period)==2 else (period,period)
        trows=rows("SELECT * FROM tracker_rows WHERE student_id=? AND record_date BETWEEN ? AND ? ORDER BY record_date,source_row,id",(active['id'],start.isoformat(),end.isoformat()))
        obs=rows("SELECT o.*,g.area,g.description,g.target,g.unit FROM observations o LEFT JOIN goals g ON g.id=o.goal_id WHERE o.student_id=? AND o.observed_on BETWEEN ? AND ? ORDER BY o.observed_on",(active['id'],start.isoformat(),end.isoformat()))


        # auto sample EH/LA if no data
        if active['name'] in ("EH","LI") and not trows:
            import sqlite3
            from iep_app.db import DB_PATH
            _db=sqlite3.connect(DB_PATH,timeout=30); _cur=_db.cursor()
            _vals=[(8,10,7),(9,9,8),(7,8,9),(10,11,9),(11,12,10)] if active['name']=="EH" else [(2,1,0),(3,2,1),(3,2,2),(4,3,3),(4,4,3)]
            _cur.execute("DELETE FROM tracker_rows WHERE student_id=? AND source_type='SAMPLE'",(active['id'],))
            for i,(b,a,sel) in enumerate(_vals):
                _cur.execute("INSERT INTO tracker_rows(student_id,record_date,weekday,time_label,activity,behavior_s,behavior_t,adaptive_s,adaptive_t,sel_s,sel_t,elopement,noncompliance,para_level,stayed,notes,source_type,review_status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",(active['id'],f"2026-12-{14+i}","","","SAMPLE",b,12,a,12,sel,12,0,max(0,3-i),"2","Y","SAMPLE synthetic data","SAMPLE","Sample"))
            _db.commit(); _db.close(); st.rerun()
        # Review360-style report: summary first, remarks last
        with st.expander("Customize Report (optional)"):
            chart_type=st.radio("Chart type",["Line","Bar","Table only"],horizontal=True,key="chart_type")
            show_tables=st.checkbox("Show data tables under graphs",True,key="show_tables")
        st.markdown("### Daily Chart / ABC Report" if report_section!="IEP Report" else "### IEP Progress Report")
        share_to=st.radio("Share this report with",["Parent","Gen ed teacher","Paraeducator","Admin / IEP team","Only me"],horizontal=True)
        st.caption(f"Download PDF below, send to {share_to} through school email/Teams. No public link.")
        tracker_summary=[]
        for goal,s_key,t_key in GOALS:
            ts,tt,rate=weighted_rate(trows,s_key,t_key)
            tracker_summary.append({"Goal":goal,"Success S":ts,"Chances T":tt,"Rate %":round(rate*100,1) if rate is not None else None,"Target %":80,"Status":"No data" if rate is None else ("On track" if rate>=0.8 and tt>=10 else "Keep collecting" if tt<10 else "Below target")})
        remarks=list({(r['record_date'],r['time_label'],r['activity'],r['notes']):{"Date":r['record_date'],"Time":r['time_label'],"Activity":r['activity'],"Para":r['para_level'],"Stayed":r['stayed'],"Remark":r['notes']} for r in trows if (r['notes'] or '').strip()}.values())
        try: abc_rows=rows("SELECT * FROM abc_rows WHERE student_id=? AND record_date BETWEEN ? AND ? ORDER BY record_date",(active['id'],start.isoformat(),end.isoformat()))
        except Exception: abc_rows=[]
        _daily_tabs={"EH":["Summary","Stayed in Spot","Safe Body","Follow Directions","Stars / Computer Time","Remarks"],"LI":["Summary","Academic","Adaptive","Social","Safety","SDI Minutes","ABC","Remarks"],"NJP":["Summary","Behavior","Independence","Incidents / ABC","Remarks"]}
        _tabs=_daily_tabs.get(active['name'],_daily_tabs["NJP"]) if report_section!="IEP Report" else ["Summary","Goals & Chart","Behavior","Independence","Incidents / ABC","Remarks"]
        if st.session_state.get("report_tab") not in _tabs: st.session_state.report_tab="Summary"
        _cols=st.columns(len(_tabs))
        for _col,_label in zip(_cols,_tabs): _col.button(_label,use_container_width=True,type="primary" if st.session_state.report_tab==_label else "secondary",on_click=lambda t=_label: st.session_state.update(report_tab=t))
        tab1=tab2=tabB=tabI=tab3=tab4=st.container()
        if st.session_state.report_tab=="Summary":
            c1,c2,c3,c4=st.columns(4)
            c1.metric("Data days",len({r['record_date'] for r in trows})); c2.metric("Data rows",len(trows))
            c3.metric("Elopement",sum(r['elopement'] or 0 for r in trows)); c4.metric("Non-compliance",sum(r['noncompliance'] or 0 for r in trows))
            st.dataframe(pd.DataFrame(tracker_summary),hide_index=True,use_container_width=True)
            st.caption("Blank = not observed, not failure. Small T = little data.")
        if st.session_state.report_tab=="Goals & Chart":
            daily=[]
            for d in sorted({r['record_date'] for r in trows}):
                day=[r for r in trows if r['record_date']==d]
                for goal,sk,tk in GOALS:
                    ts,tt,rate=weighted_rate(day,sk,tk)
                    if rate is not None: daily.append({"Date":d,"Goal":goal,"Rate %":round(rate*100,1),"S":ts,"T":tt})
            if daily:
                fig=px.line(pd.DataFrame(daily),x="Date",y="Rate %",color="Goal",markers=True,hover_data=["S","T"],title="Goal progress over time")
                fig.add_hline(y=80,line_dash="dash",annotation_text="Target 80%"); fig.update_layout(height=360,yaxis_range=[0,105]); st.plotly_chart(fig,use_container_width=True)
            else: st.info("No complete S/T pairs yet for chart.")
            if gs: st.dataframe(pd.DataFrame(gs)[["area","description","target","unit"]].rename(columns={"area":"Area","description":"Goal","target":"Target","unit":"Unit"}),hide_index=True,use_container_width=True)
        if st.session_state.report_tab=="Behavior":
            _df=pd.DataFrame(trows)
            if not _df.empty:
                for _c in ["elopement","noncompliance"]: _df[_c]=pd.to_numeric(_df[_c],errors="coerce")
                _daily=_df.groupby("record_date")[["elopement","noncompliance"]].sum(min_count=1).reset_index()
                st.markdown("#### Elopement by day"); st.plotly_chart(px.bar(_daily,x="record_date",y="elopement"),use_container_width=True); st.dataframe(_daily[["record_date","elopement"]],hide_index=True)
                st.markdown("#### Non-compliance by day"); st.plotly_chart(px.bar(_daily,x="record_date",y="noncompliance"),use_container_width=True); st.dataframe(_daily[["record_date","noncompliance"]],hide_index=True)
            else: st.info("No Recorded Data")
        if st.session_state.report_tab=="Independence":
            _para=[r for r in trows if r['para_level']]
            if _para:
                _pc=pd.DataFrame(_para).groupby("para_level").size().reset_index(name="Blocks")
                st.markdown("#### Para support distribution"); st.plotly_chart(px.bar(_pc,x="para_level",y="Blocks"),use_container_width=True); st.dataframe(_pc,hide_index=True)
            _stayed=[r for r in trows if r['stayed'] in ("Y","N")]
            if _stayed:
                _yes=sum(r['stayed']=="Y" for r in _stayed); st.metric("Stayed in assigned area",f"{_yes}/{len(_stayed)} ({round(_yes/len(_stayed)*100)}%)")
                st.dataframe(pd.DataFrame(_stayed)[["record_date","time_label","activity","stayed","para_level"]],hide_index=True)
            if not _para and not _stayed: st.info("No Recorded Data")
        if st.session_state.report_tab=="Incidents / ABC":
            if abc_rows: st.dataframe(pd.DataFrame(abc_rows),hide_index=True,use_container_width=True)
            else: st.info("No ABC incidents in this date range.")
        if st.session_state.report_tab=="Remarks":
            if remarks: st.dataframe(pd.DataFrame(remarks),hide_index=True,use_container_width=True)
            else: st.info("No para remarks in this date range.")
        if st.session_state.report_tab not in ["Summary","Goals & Chart","Behavior","Independence","Incidents / ABC","Remarks"]:
            st.markdown(f"### {st.session_state.report_tab} - {active['name']}")
            _df=pd.DataFrame(trows)
            if not _df.empty:
                _col={"Stayed in Spot":"behavior_s","Safe Body":"adaptive_s","Follow Directions":"sel_s","Academic":"behavior_s","Adaptive":"adaptive_s","Social":"sel_s"}.get(st.session_state.report_tab,"behavior_s")
                st.plotly_chart(px.bar(_df,x="record_date",y=_col,title=st.session_state.report_tab),use_container_width=True)
                st.dataframe(_df[["record_date",_col,"notes"]],hide_index=True)
            else: st.info("No Recorded Data yet. Students -> Load SAMPLE, then Daily Reports Dec 14-18.")
        from reportlab.lib import colors as _c
        from collections import Counter
        buf=BytesIO(); cv=canvas.Canvas(buf,pagesize=letter); y=750
        def L(txt,bold=False,size=10):
            global y
            if y<60: cv.showPage(); y=750
            cv.setFont("Helvetica-Bold" if bold else "Helvetica",size); cv.drawString(48,y,str(txt)[:112]); y-=16
        def BAR(label,val,maxv):
            global y
            L(f"{label}: {val}",True,11)
            cv.setFillColor(_c.HexColor('#e6eaf1')); cv.rect(55,y-14,400,18,stroke=1,fill=1)
            if maxv: cv.setFillColor(_c.HexColor('#2456a6')); cv.rect(55,y-14,max(4,400*val/maxv),18,stroke=0,fill=1)
            cv.setFillColor(_c.black); y-=34
        def VCHART(title,labels,vals):
            global y
            L(title,True,14); y-=10
            if y<260: cv.showPage(); y=750
            _mx=max(vals+[1]); _x0=70; _y0=y-180; _w=460; _h=170
            cv.setStrokeColor(_c.HexColor('#cccccc'))
            for i in range(_mx+1):
                _yy=_y0+_h*i/_mx; cv.line(_x0,_yy,_x0+_w,_yy); cv.setFillColor(_c.black); cv.setFont("Helvetica",8); cv.drawRightString(_x0-5,_yy-3,str(i))
            _bw=_w/max(len(vals),1)*0.55
            for i,(lab,v) in enumerate(zip(labels,vals)):
                _x=_x0+_w*(i+0.5)/len(vals)-_bw/2; _bh=_h*(v or 0)/_mx
                cv.setFillColor(_c.HexColor('#2456a6')); cv.rect(_x,_y0,_bw,_bh,stroke=0,fill=1)
                cv.setFillColor(_c.black); cv.setFont("Helvetica",8); cv.drawCentredString(_x+_bw/2,_y0-14,str(lab)[5:])
                if v: cv.drawCentredString(_x+_bw/2,_y0+_bh+4,str(v))
            y=_y0-34
        _tab=st.session_state.get('report_tab','Summary')
        L(f"{active['name']} - {_tab} Report",True,20); L(f"Student: {active['name']}   Period: {start} to {end}"); y-=8
        if active['name'] in ("EH","LI"):
            _labels={"EH":[("Stayed in Spot","behavior_s"),("Safe Body","adaptive_s"),("Follow Directions","sel_s")],"LI":[("Academic","behavior_s"),("Adaptive","adaptive_s"),("Social","sel_s")]}[active['name']]
            _days=sorted({r['record_date'] for r in trows})
            for _title,_col in _labels:
                VCHART(_title,_days,[sum(r[_col] or 0 for r in trows if r['record_date']==d) for d in _days])
                for d in _days: L(f"{d}  {_title} {sum(r[_col] or 0 for r in trows if r['record_date']==d)}")
            if active['name']=="EH":
                _stars=[sum((r['behavior_s'] or 0)+(r['adaptive_s'] or 0)+(r['sel_s'] or 0) for r in trows if r['record_date']==d) for d in _days]
                VCHART("Stars Earned",_days,_stars)
                for d,v in zip(_days,_stars): L(f"{d}  Stars {v}  Computer time earned {v//3} (delivered not inferred)")
            else:
                L("SDI Minutes: Adaptive 180 Social 50 Reading 20 Math 20 Total 270 | Behavioral support 150 separate",True,11)
                L("ABC: possible function is hypothesis for team review, not confirmed.")
        if active['name'] not in ("EH","LI"):
            for r in tracker_summary: BAR(r['Goal']+" "+(str(r['Rate %'])+'%' if r['Rate %'] is not None else 'no data'),r['Rate %'] or 0,100); L(f"  S/T {r['Success S']}/{r['Chances T']} Target 80% {r['Status']}")
            L(f"Elopement {sum(r['elopement'] or 0 for r in trows)} | Non-compliance {sum(r['noncompliance'] or 0 for r in trows)} | Rows {len(trows)}")
        if True:
            _days=sorted({r['record_date'] for r in trows})
            VCHART("Elopement by day",_days,[sum(r['elopement'] or 0 for r in trows if r['record_date']==d) for d in _days])
            for d in _days: L(f"{d}  Elopement {sum(r['elopement'] or 0 for r in trows if r['record_date']==d)}")
            VCHART("Non-compliance by day",_days,[sum(r['noncompliance'] or 0 for r in trows if r['record_date']==d) for d in _days])
            for d in _days: L(f"{d}  Non-compliance {sum(r['noncompliance'] or 0 for r in trows if r['record_date']==d)}")
        if True:
            _cnt=Counter(r['para_level'] for r in trows if r['para_level']); _mx=max(_cnt.values(),default=1)
            VCHART('Para support distribution',[f'Level {k}' for k in _cnt],list(_cnt.values())); [L(f'Para Level {k}: {v} blocks') for k,v in _cnt.most_common()]
            _st=[r for r in trows if r['stayed'] in ("Y","N")]; _y=sum(r['stayed']=="Y" for r in _st); L(f"Stayed in assigned area: {_y}/{len(_st)}" if _st else "Stayed: No Recorded Data",True,12)
        if True:
            for r in remarks: L(f"{r['Date']} {r['Activity']}: {r['Remark']}")
            if not remarks: L("No remarks in this period.")
        if True:
            if abc_rows:
                for r in abc_rows: L(f"{r['record_date']} {r['setting']}: {r['behavior']} | Before: {r['antecedent']} | After: {r['consequence']}")
            else: L("No ABC incidents in this period.")

        L("Blank = not observed, not failure. Confidential - school use only.")
        cv.save()
        st.download_button(f"⬇ Download Complete {active['name']} Report PDF (all graphs + data)",buf.getvalue(),file_name=f"{active['name']}_{st.session_state.get('report_tab','Summary').replace(' ','_')}_{start}_{end}.pdf",mime="application/pdf")
        if report_section=="IEP Report":
            st.divider(); st.caption("Extra tools below") if report_section=="IEP Report" else None
            st.markdown(f"#### {active['name']} · {start:%b %d} – {end:%b %d, %Y}")
            summary=[]
            if gs:
                for g in gs:
                    vals=[o['value'] for o in obs if o['goal_id']==g['id']]; summary.append({"Area":g['area'],"Goal":g['description'],"Recent mean":round(sum(vals)/len(vals),1) if vals else None,"Target":g['target'],"Unit":g['unit'],"Observations":len(vals)})
                st.dataframe(pd.DataFrame(summary),hide_index=True,use_container_width=True)
            tracker_summary=[]
            if trows:
                st.markdown(f"#### Imported tracker summary ({len(trows)} rows)")
                for goal,s_key,t_key in GOALS:
                    ts,tt,rate=weighted_rate(trows,s_key,t_key)
                    tracker_summary.append({"Goal":goal,"Successes (S)":ts,"Opportunities (T)":tt,"Weighted rate %":round(rate*100,1) if rate is not None else None,"Target %":80})
                st.dataframe(pd.DataFrame(tracker_summary),hide_index=True,use_container_width=True)
                st.caption(f"Recorded BIP counts in range: elopement {sum(r['elopement'] or 0 for r in trows)}, non-compliance {sum(r['noncompliance'] or 0 for r in trows)} (blank cells are unobserved, not zero).")
            remarks=[{"Date":r['record_date'],"Time":r['time_label'],"Activity":r['activity'],"Para level":r['para_level'],"Stayed":r['stayed'],"Para remarks":r['notes'],"Staff":r['staff']} for r in trows if (r['notes'] or "").strip()]
            if remarks:
                st.markdown(f"#### Para remarks ({len(remarks)})")
                st.dataframe(pd.DataFrame(remarks),hide_index=True,use_container_width=True)
            st.caption("Report includes data entered in the selected date range. Review for accuracy before sharing.")
            # ---- Auto summaries: no manual writing ----
            def _rate_text(rows_,sk,tk):
                ts,tt,rate=weighted_rate(rows_,sk,tk)
                return ts,tt,rate,(f"{ts}/{tt} = {rate*100:.0f}%" if rate is not None else "no complete data")
            def _verdict(tt,rate):
                if tt<10 or rate is None: return "NOT ENOUGH DATA - keep collecting, do not judge yet"
                if rate>=0.8: return "ON TRACK - at/above 80% target, keep instruction, consider fading support"
                if rate>=0.5: return "MOVING - below target, keep instruction, check prompts/strategy consistency"
                return "NEEDS CHANGE - well below target, review instruction, task level, prompts, and strategy"
            all_trows=rows("SELECT * FROM tracker_rows WHERE student_id=? ORDER BY record_date",(active['id'],))
            t_inputs=rows("SELECT * FROM teacher_inputs WHERE student_id=? ORDER BY observed_on DESC",(active['id'],))
            if all_trows:
                last_day=date.fromisoformat(all_trows[-1]['record_date'])
                recent=[r for r in all_trows if date.fromisoformat(r['record_date'])>last_day-timedelta(days=14)]
                prior=[r for r in all_trows if last_day-timedelta(days=28)<date.fromisoformat(r['record_date'])<=last_day-timedelta(days=14)]
                lines=[f"2-WEEK SELF CHECK - {active['name']}",f"Period ending {last_day.isoformat()} (last 14 days vs prior 14 days)",""]
                for goal,sk,tk in GOALS:
                    ts,tt,rate,txt=_rate_text(recent,sk,tk); _,ptt,prate,ptxt=_rate_text(prior,sk,tk)
                    trend=""
                    if rate is not None and prate is not None: trend=f" (prior: {ptxt}, change {rate*100-prate*100:+.0f} points)"
                    lines += [f"{goal}: {txt}{trend}",f"  -> {_verdict(tt,rate)}"]
                lines += ["",f"BIP recorded (last 14d): elopement {sum(r['elopement'] or 0 for r in recent)}, non-compliance {sum(r['noncompliance'] or 0 for r in recent)} (blank = not recorded)",
                          f"Teacher inputs saved: {len(t_inputs)} total", ""]
                for ti in t_inputs[:10]:
                    lines.append(f"- {ti['observed_on']} {ti['teacher']} {ti['setting']}: {ti['goal_area']} | {ti['rating']} | Strategy: {ti['strategies'] or '-'} | {ti['comment'] or ''}")
                lines += ["","My focus next 2 weeks: (app fills from verdicts above - lowest goal first, keep what is on track)"]
                biweekly="\n".join(lines)
                st.markdown("#### Auto 2-week self check (no manual writing)")
                st.text_area("Copy into email to yourself",biweekly,height=260)
                a,b=st.columns(2)
                a.download_button("Download 2-week self email (.txt)",biweekly,file_name=f"biweekly_check_{last_day.isoformat()}.txt",mime="text/plain")
                tri=[f"TRIMESTER PROGRESS REPORT DRAFT - {active['name']}",f"Data: {all_trows[0]['record_date']} to {all_trows[-1]['record_date']} ({len(all_trows)} tracker block rows)",""]
                for goal,sk,tk in GOALS:
                    ts,tt,rate,txt=_rate_text(all_trows,sk,tk)
                    tri += [f"{goal} goal: {txt} (target 80% = 4 of 5)",f"  Progress judgment: {_verdict(tt,rate)}"]
                tri += ["",f"BIP recorded total: elopement {sum(r['elopement'] or 0 for r in all_trows)}, non-compliance {sum(r['noncompliance'] or 0 for r in all_trows)} (blank cells unobserved, not zero).",
                        f"Teacher inputs: {len(t_inputs)}; para remarks: {sum(1 for r in all_trows if (r['notes'] or '').strip())}.",
                        "","Review before sending: confirm goal wording/baselines, add academic probe data (speech goals are SLP-owned, not tracked here), remove identifiers as required."]
                trimester="\n".join(tri)
                b.download_button("Download trimester progress draft (.txt)",trimester,file_name=f"trimester_progress_{last_day.isoformat()}.txt",mime="text/plain")
            xlsx=BytesIO()
            with pd.ExcelWriter(xlsx,engine="openpyxl") as writer:
                pd.DataFrame(summary if gs else []).to_excel(writer,index=False,sheet_name="Goal summary"); pd.DataFrame(obs).to_excel(writer,index=False,sheet_name="Observations"); pd.DataFrame(tracker_summary).to_excel(writer,index=False,sheet_name="Tracker summary"); pd.DataFrame(trows).to_excel(writer,index=False,sheet_name="Tracker rows"); pd.DataFrame(remarks).to_excel(writer,index=False,sheet_name="Para remarks")
            st.download_button("Download Excel report",xlsx.getvalue(),file_name=f"{active['name'].replace(' ','_')}_progress.xlsx",mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            pdfbuf=BytesIO(); c=canvas.Canvas(pdfbuf,pagesize=letter); c.setFont("Helvetica-Bold",18); c.drawString(48,750,"IEP Progress Summary"); c.setFont("Helvetica",11); c.drawString(48,725,f"Student: {active['name']}   Grade: {active['grade'] or '—'}"); c.drawString(48,708,f"Period: {start.isoformat()} to {end.isoformat()}"); y=675
            for row in tracker_summary:
                c.setFont("Helvetica-Bold",11); c.drawString(48,y,row['Goal']+" (tracker)"); y-=16; c.setFont("Helvetica",9)
                rate=row['Weighted rate %']; c.drawString(55,y,f"S/T: {row['Successes (S)']}/{row['Opportunities (T)']}   Weighted rate: {str(rate)+'%' if rate is not None else 'No complete S/T data'}   Target: 80%"); y-=26
                if y<70: c.showPage(); y=750
            if remarks:
                c.setFont("Helvetica-Bold",13); c.drawString(48,y,"Para remarks"); y-=20
                for r in remarks:
                    c.setFont("Helvetica-Bold",9); c.drawString(48,y,f"{r['Date']}  {r['Time']}  {r['Activity']}  (para {r['Para level'] or '-'}, stayed {r['Stayed'] or '-'})"); y-=13
                    c.setFont("Helvetica",9)
                    text=r['Para remarks']
                    while text:
                        c.drawString(55,y,text[:105]); text=text[105:]; y-=12
                        if y<70: c.showPage(); y=750
                    y-=6
                    if y<70: c.showPage(); y=750
            for row in (summary if gs else []):
                c.setFont("Helvetica-Bold",11); c.drawString(48,y,row['Area']); y-=16; c.setFont("Helvetica",9)
                text=row['Goal'][:115]; c.drawString(55,y,text); y-=14; mean=row['Recent mean']; c.drawString(55,y,f"Mean: {mean if mean is not None else 'No data'} {row['Unit']}   Target: {row['Target']} {row['Unit']}   Observations: {row['Observations']}"); y-=26
                if y<70: c.showPage(); y=750
            c.save(); st.download_button("Download PDF report",pdfbuf.getvalue(),file_name=f"{active['name'].replace(' ','_')}_progress.pdf",mime="application/pdf")
        else: st.info("Add a student to build a report.")
elif page=="Teacher quick input":
    st.subheader("Teacher Input - Jan 6, 2027 cycle")
    st.caption("Share each app only with its Ms. teacher on Jan 6. Submit by Sunday Jan 10. Monday Jan 11 remind non-responders only.")
    import json,os
    _data=json.load(open(os.path.join(os.path.dirname(__file__),"caseload.json")))
    for _t,_goals in _data['teachers'].items():
        _stu=sorted({g['initials'] for g in _goals})
        c1,c2,c3=st.columns([2,2,1])
        c1.write(f"**Ms. {_t}** - {', '.join(_stu)} - {len(_goals)} goals")
        c2.write(_data['emails'][_t])
        c3.link_button("Open app",_data['links'][_t])
    st.divider()
    st.subheader("Paste teacher answer email")
    st.caption("When teacher submits Power App, answer email comes to you. Paste full email here, app saves answers. No manual typing.")
    ans=st.text_area("Paste answer email here",height=180,key="teacher_answer_paste")
    if st.button("Save teacher answers",type="primary",use_container_width=True) and ans.strip():
        import re
        saved=0
        for line in ans.splitlines():
            m=re.match(r"\s*([A-Z]{2})\s*-\s*([^:]+):\s*(\d+/\d+|\d+-\d+%|\d+%)",line)
            if m:
                stu=rows("SELECT id FROM students WHERE name=?",(m.group(1),))
                if stu:
                    execute("INSERT INTO teacher_inputs(student_id,goal_area,observed_on,teacher,setting,activity,rating,strategies,comment) VALUES(?,?,?,?,?,?,?,?,?)",(stu[0]['id'],m.group(2).strip(),date.today().isoformat(),"Power App","","",m.group(3),"",""))
                    saved+=1
        st.success(f"Saved {saved} teacher answers.") if saved else st.warning("No answers found. Paste full email with KH - SEL: 3/5 format.")
        with st.expander("Make 1-click email for teachers (no form to open)"):
            st.caption("Teacher reads email, clicks ONE button per goal. Click opens a ready reply to you - they just press Send, and can type a comment/strategy before sending if they want.")
            reply_to=st.text_input("Your school email (replies come here)",placeholder="you@school.edu")
            code=st.text_input("Student code for email subject (no full name needed)",value="Student A")
            goals_email=[
                ("Behavior","Asked for help/break and came back to work"),
                ("Adaptive","Did daily routine/transition by himself"),
                ("SEL","Talked with a friend, back and forth"),
            ]
            ratings_email=["By himself","Little help","Not yet"]
            html_parts=[f"<p>Hi, quick 10-second check for <b>{code}</b> this week. Please click one button for each goal. A ready reply will open - just press <b>Send</b>. Add a comment or strategy only if you want. Thank you!</p>"]
            for area,label in goals_email:
                st.markdown(f"**{area}: {label}**")
                links=[]
                for rating in ratings_email:
                    subject=quote(f"[{code}] {area}: {rating}")
                    body=quote("Strategy I used: \nComment: ")
                    href=f"mailto:{reply_to}?subject={subject}&body={body}" if reply_to else "#"
                    links.append(f"[{rating}]({href})")
                st.markdown(" &nbsp; ".join(links))
                btns=" ".join(
                    f'<a href="mailto:{reply_to}?subject={quote(f"[{code}] {area}: {r}")}&body={quote("Strategy I used: \nComment: ")}" style="display:inline-block;padding:10px 16px;margin:4px;background:#24406e;color:#fff;text-decoration:none;border-radius:8px;font-family:Arial">{r}</a>'
                    for r in ratings_email)
                html_parts.append(f"<p><b>{area}:</b> {label}<br>{btns}</p>")
            html_parts.append("<p>Thank you for helping us track progress.</p>")
            email_html="\n".join(html_parts)
            st.download_button("Download email HTML (open, copy all, paste into email)",email_html,file_name="teacher_1click_email.html",mime="text/html")
            st.caption("True one-click recording with no Send press needs a district-approved hosted link; mailto buttons are the no-form, no-login version that works in Outlook/Gmail today.")

        with st.expander("Caseload roster: each student -> their own teachers (one-time upload)"):
            st.caption("Upload CSV/Excel once: columns student_name, teacher_name, teacher_email, role. Student name must match Active student profile name/code in app. After this, Wednesday emails are grouped by teacher - one email per teacher with only their students.")
            roster=st.file_uploader("Roster file",type=["csv","xlsx"],key="roster")
            if roster is not None:
                try:
                    rdf=pd.read_csv(roster) if roster.name.lower().endswith(".csv") else pd.read_excel(roster)
                    rdf.columns=[str(c).strip().lower() for c in rdf.columns]
                    st.dataframe(rdf.head(20),hide_index=True,use_container_width=True)
                    if st.button("Save roster"):
                        saved=skipped=0
                        for _,r in rdf.iterrows():
                            match=[x for x in students if x['name'].strip().lower()==str(r.get('student_name','')).strip().lower()]
                            if not match or not str(r.get('teacher_email','')).strip(): skipped+=1; continue
                            execute("INSERT OR IGNORE INTO student_teachers(student_id,teacher_name,teacher_email,role) VALUES(?,?,?,?)",
                                    (match[0]['id'],str(r.get('teacher_name','')),str(r.get('teacher_email','')).strip(),str(r.get('role','Gen ed'))))
                            saved+=1
                        st.success(f"Roster saved: {saved} links, {skipped} skipped (student not in app or email missing)."); st.rerun()
                except Exception as e: st.error(f"Could not read roster: {e}")
            links=rows("SELECT s.name student,t.teacher_name,t.teacher_email,t.role FROM student_teachers t JOIN students s ON s.id=t.student_id ORDER BY t.teacher_email,s.name")
            if links:
                st.dataframe(pd.DataFrame(links),hide_index=True,use_container_width=True)
                reply2=st.text_input("Your school email for grouped teacher emails",placeholder="you@school.edu",key="reply_grouped")
                from collections import defaultdict
                by_teacher=defaultdict(list)
                for l in links: by_teacher[(l['teacher_name'],l['teacher_email'])].append(l['student'])
                for (tname,temail),studs in by_teacher.items():
                    parts=[f"<p>Hi {tname}, quick 10-second check for your students this week. Click one button per goal, press Send. Comment/strategy only if you want. Thank you!</p>"]
                    for stud in sorted(set(studs)):
                        parts.append(f"<h3>{stud}</h3>")
                        for area,label in [("Behavior","Asked for help/break and came back"),("Adaptive","Daily routine/transition by himself"),("SEL","Talked with a friend, back and forth")]:
                            btns=" ".join(f'<a href="mailto:{reply2}?subject={quote(f"[{stud}] {area}: {r}")}&body={quote("Strategy I used: \nComment: ")}" style="display:inline-block;padding:9px 14px;margin:3px;background:#24406e;color:#fff;text-decoration:none;border-radius:8px;font-family:Arial">{r}</a>' for r in ["By himself","Little help","Not yet"])
                            parts.append(f"<p><b>{area}:</b> {label}<br>{btns}</p>")
                    st.download_button(f"Email for {tname or temail} ({len(set(studs))} students)", "\n".join(parts),
                                       file_name=f"teacher_email_{temail.split('@')[0]}.html",mime="text/html",key=f"dl_{temail}")

        with st.expander("Import teacher email replies (paste subjects - no manual entry)"):
            st.caption("In Outlook, select teacher replies, copy subject lines, paste here. Format: [Student] Area: Choice. One per line.")
            paste=st.text_area("Paste reply subjects",key="reply_paste",height=120)
            if st.button("Import pasted replies") and paste.strip():
                import re as _re
                saved=0
                for line in paste.splitlines():
                    m=_re.search(r"\[(.+?)\]\s*(.+?):\s*(.+)",line.strip())
                    if not m: continue
                    execute("INSERT INTO teacher_inputs(student_id,goal_area,observed_on,teacher,setting,activity,rating,strategies,comment) VALUES(?,?,?,?,?,?,?,?,?)",
                            (sid,m.group(2).strip(),str(date.today()),"Email reply","","",m.group(3).strip(),"",m.group(1).strip()))
                    saved+=1
                st.success(f"Imported {saved} teacher replies for active student."); st.rerun()

        with st.expander("Import teacher response Excel (from Power Automate log)"):
            up=st.file_uploader("Upload Teacher_Response_Log.xlsx",type=["xlsx"],key="resp_xlsx")
            if up and st.button("Import response rows"):
                import openpyxl as _ox
                wb=_ox.load_workbook(up); ws=wb.active; saved=0
                for row in ws.iter_rows(min_row=2,values_only=True):
                    if not row or not row[5]: continue
                    execute("INSERT INTO teacher_inputs(student_id,goal_area,observed_on,teacher,setting,activity,rating,strategies,comment) VALUES(?,?,?,?,?,?,?,?,?)",
                            (sid,str(row[3] or ""),str(row[0] or date.today())[:10],str(row[1] or ""),"",str(row[4] or ""),str(row[5]),"",str(row[6] or "")))
                    saved+=1
                st.success(f"Imported {saved} teacher response rows."); st.rerun()

        with st.expander("Paste teacher answer email - auto extract to data"):
            paste2=st.text_area("Paste full answer email body",key="answer_paste",height=140)
            if st.button("Extract answers from email") and paste2.strip():
                import re as _re2
                saved=0
                for line in paste2.splitlines():
                    m=_re2.match(r"\s*(.+?)\s*:\s*(By self|Little Help|Not yet|No chance)\s*$",line.strip(),_re2.I)
                    if not m: continue
                    execute("INSERT INTO teacher_inputs(student_id,goal_area,observed_on,teacher,setting,activity,rating,strategies,comment) VALUES(?,?,?,?,?,?,?,?,?)",
                            (sid,m.group(1).strip(),str(date.today()),"Email forward","","",m.group(2).title(),"",""))
                    saved+=1
                st.success(f"Extracted {saved} answers from email."); st.rerun()
        inputs=rows("SELECT observed_on,teacher,goal_area,setting,rating,strategies,comment FROM teacher_inputs WHERE student_id=? ORDER BY observed_on DESC,id DESC LIMIT 50",(active['id'],))
        st.markdown("#### Recent teacher inputs")
        if inputs: st.dataframe(pd.DataFrame(inputs),hide_index=True,use_container_width=True)
        else: st.caption("No teacher inputs yet for this student.")

elif page=="Import & review":
    st.subheader("Import tracker Excel & transcribe scanned PDF")
    st.info("Files stay on this computer. Handwriting is never auto-finalized: check every value against the page image before saving. Blank = unobserved (leave blank); 0 = observed zero.")
    if not active:
        st.info("Add a student first (Students page). Use initials or a code name until district-approved storage is in place.")
    else:
        st.markdown(f"Importing for: **{active['name']}** (change in the left sidebar)")
        tab_extract,tab_excel,tab_pdf,tab_queue=st.tabs(["★ Verified extraction import (USE THIS)","Excel tracker import","Manual PDF typing (not extraction)","Review queue"])
        with tab_excel:
            monday=st.date_input("Monday of the tracker week",date.today()-timedelta(days=date.today().weekday()),key="import_monday")
            upload=st.file_uploader("Filled Mon-Fri tracker workbook (.xlsx)",type=["xlsx"],key="excel_upload")
            if upload:
                parsed,warnings=parse_workbook(upload.getvalue(),monday)
                for w in warnings: st.warning(w)
                if not parsed:
                    st.warning("No filled data rows found. This looks like the blank template - fill S/T, counts, para level, stayed, or notes in the Mon-Fri sheets, then import again.")
                else:
                    errors=validate_rows(parsed)
                    st.markdown(f"**Preview: {len(parsed)} filled block rows** from {upload.name}")
                    st.dataframe(pd.DataFrame(parsed)[["record_date","weekday","time_label","activity","behavior_s","behavior_t","adaptive_s","adaptive_t","sel_s","sel_t","elopement","noncompliance","para_level","stayed","notes"]],hide_index=True,use_container_width=True)
                    for e in errors: st.error(e)
                    replace=st.checkbox("Replace existing Excel-import rows for these dates (avoids duplicates on re-import)",value=True)
                    if st.button("Save imported rows",type="primary",disabled=bool(errors)):
                        if replace:
                            for d in sorted({r['record_date'] for r in parsed}):
                                execute("DELETE FROM tracker_rows WHERE student_id=? AND record_date=? AND source_type='Excel import'",(active['id'],d))
                        for r in parsed:
                            r["source_file"]=upload.name
                            execute(f"INSERT INTO tracker_rows(student_id,{','.join(FIELDS)}) VALUES(?,{','.join('?'*len(FIELDS))})",(active['id'],*[r[f] for f in FIELDS]))
                        execute("INSERT INTO uploads(filename,uploaded_at,status,notes) VALUES(?,?,?,?)",(upload.name,datetime.now().isoformat(timespec='minutes'),"Imported",f"{len(parsed)} tracker rows, week of {monday.isoformat()}"))
                        st.success(f"Saved {len(parsed)} rows. See Tracker charts."); st.rerun()
        with tab_pdf:
            st.warning("This tab is MANUAL typing only - it does not extract the PDF. If you already have the extraction Excel file, do NOT use this tab. Click the **Verified extraction import** tab above instead.")
            st.markdown("Upload the **whole scanned PDF** - every page is one day. All pages appear below; transcribe each day, then save all pages together.")
            pdf=st.file_uploader("Scanned daily tracker PDF (all pages)",type=["pdf"],key="pdf_upload")
            if pdf:
                try:
                    import pymupdf as fitz
                    from PIL import Image
                    doc=fitz.open(stream=pdf.getvalue(),filetype="pdf")
                    st.success(f"{pdf.name}: {len(doc)} pages = {len(doc)} days. Open each day below, set its date from the page, transcribe, then use Save ALL pages at the bottom.")
                    rotate=st.selectbox("Rotate page images",["90° clockwise (usual for these scans)","No rotation","90° counter-clockwise"],key="pdf_rotate")
                    page_inputs=[]
                    for page_no in range(1,len(doc)+1):
                        with st.expander(f"Day / Page {page_no} of {len(doc)}",expanded=(page_no==1)):
                            pix=doc[page_no-1].get_pixmap(dpi=130)
                            img=Image.frombytes("RGB",[pix.width,pix.height],pix.samples)
                            if rotate.startswith("90° clockwise"): img=img.rotate(-90,expand=True)
                            elif rotate.startswith("90° counter"): img=img.rotate(90,expand=True)
                            st.image(img,caption=f"Page {page_no} - transcribe exactly what is written; leave blank cells blank.",use_container_width=True)
                            c1,c2,c3=st.columns(3)
                            rec_date=c1.date_input("Date on this page",date.today(),key=f"pdf_date_{page_no}")
                            attendance=c2.selectbox("Attendance",["","present","absent","partial"],key=f"pdf_att_{page_no}")
                            staff=c3.text_input("Staff on page",key=f"pdf_staff_{page_no}")
                            grid=pd.DataFrame([{"Time":t,"Activity":a,"Behavior S":None,"Behavior T":None,"Adaptive S":None,"Adaptive T":None,"SEL S":None,"SEL T":None,"Elopement":None,"Non-compliance":None,"Para level":"","Stayed Y/N":"","Notes":""} for t,a in PAPER_SCHEDULE])
                            edited=st.data_editor(grid,hide_index=True,use_container_width=True,key=f"pdf_grid_{pdf.name}_{page_no}")
                            page_inputs.append((page_no,rec_date,attendance,staff,edited))
                    st.caption("Tally marks: type the number (for example ||| = 3). Para level can be 1, 2, 3, 4, Mixed, or like 3&4. If handwriting is unclear, leave it blank and note it - do not guess.")
                    if st.button(f"Save ALL {len(doc)} pages / days",type="primary"):
                        all_rows=[]; all_errors=[]
                        for page_no,rec_date,attendance,staff,edited in page_inputs:
                            for i,row in edited.iterrows():
                                vals=[row[c] for c in edited.columns[2:]]
                                if all(v is None or (isinstance(v,str) and not v.strip()) or (isinstance(v,float) and pd.isna(v)) for v in vals): continue
                                def num(v):
                                    return None if v is None or (isinstance(v,float) and pd.isna(v)) or (isinstance(v,str) and not v.strip()) else int(v)
                                all_rows.append({"record_date":rec_date.isoformat(),"weekday":rec_date.strftime("%a"),"time_label":str(row["Time"]),"activity":str(row["Activity"]),"behavior_s":num(row["Behavior S"]),"behavior_t":num(row["Behavior T"]),"adaptive_s":num(row["Adaptive S"]),"adaptive_t":num(row["Adaptive T"]),"sel_s":num(row["SEL S"]),"sel_t":num(row["SEL T"]),"elopement":num(row["Elopement"]),"noncompliance":num(row["Non-compliance"]),"para_level":str(row["Para level"] or ""),"stayed":str(row["Stayed Y/N"] or "").strip().upper(),"notes":str(row["Notes"] or ""),"attendance":attendance,"staff":staff,"source_type":"PDF transcription","source_file":pdf.name,"source_page":page_no,"source_sheet":"","source_row":int(i)+1,"review_status":"Transcribed - verify"})
                        all_errors=validate_rows(all_rows)
                        for e in all_errors: st.error(e)
                        if not all_rows: st.warning("Nothing filled in yet. This tab needs manual typing. To import the extraction Excel instead, click the Verified extraction import tab above, type the student name/code, upload PDF_extraction_draft_VERIFY.xlsx, then Create student if needed + save rows.")
                        elif not all_errors:
                            for page_no,rec_date,attendance,staff,edited in page_inputs:
                                execute("DELETE FROM tracker_rows WHERE student_id=? AND record_date=? AND source_type='PDF transcription' AND source_file=? AND source_page=?",(active['id'],rec_date.isoformat(),pdf.name,page_no))
                            for r in all_rows:
                                execute(f"INSERT INTO tracker_rows(student_id,{','.join(FIELDS)}) VALUES(?,{','.join('?'*len(FIELDS))})",(active['id'],*[r[f] for f in FIELDS]))
                            execute("INSERT INTO uploads(filename,uploaded_at,status,notes) VALUES(?,?,?,?)",(pdf.name,datetime.now().isoformat(timespec='minutes'),"Transcribed all pages",f"{len(doc)} pages, {len(all_rows)} rows"))
                            days=sorted({r['record_date'] for r in all_rows})
                            st.success(f"Saved {len(all_rows)} rows across {len(days)} day(s): {', '.join(days)}. Open Tracker charts and set the date range to cover these days.")
                except Exception as e:
                    st.error(f"Could not open this PDF: {e}")
        with tab_extract:
            st.markdown("Upload a **verified extraction file** (.xlsx with an `Extraction_rows` sheet, or .csv) drafted from a scanned PDF. If the student code does not exist yet, saving creates that student profile automatically.")
            code=st.text_input("Student name / code (required - button stays grey until filled)",value=(active['name'] if active else ""),key="extract_code",placeholder="Type student name or initials")
            grade=st.text_input("Grade (only used if creating the profile)",value="",key="extract_grade")
            ext=st.file_uploader("Verified extraction file",type=["xlsx","csv"],key="extract_upload")
            if ext:
                try:
                    if ext.name.lower().endswith(".csv"):
                        frame=pd.read_csv(BytesIO(ext.getvalue()))
                    else:
                        book=pd.ExcelFile(BytesIO(ext.getvalue()))
                        frame=pd.read_excel(book,sheet_name="Extraction_rows" if "Extraction_rows" in book.sheet_names else book.sheet_names[0])
                    frame.columns=[str(c).strip() for c in frame.columns]
                    required=["record_date","time_label","activity"]
                    missing=[c for c in required if c not in frame.columns]
                    if missing:
                        st.error(f"Missing columns: {', '.join(missing)}. Expected columns include record_date, time_label, activity, behavior_s, behavior_t, adaptive_s, adaptive_t, sel_s, sel_t, elopement, noncompliance, para_level, stayed, notes, source_page.")
                    else:
                        def clean(v):
                            return None if v is None or (isinstance(v,float) and pd.isna(v)) or (isinstance(v,str) and not v.strip()) else v
                        def as_int(v):
                            v=clean(v); return None if v is None else int(float(v))
                        def as_text(v):
                            v=clean(v); return "" if v is None else str(v).strip()
                        parsed=[]
                        for _,row in frame.iterrows():
                            d=pd.to_datetime(row["record_date"]).date()
                            parsed.append({"record_date":d.isoformat(),"weekday":d.strftime("%a"),"time_label":as_text(row["time_label"]),"activity":as_text(row["activity"]),"behavior_s":as_int(row.get("behavior_s")),"behavior_t":as_int(row.get("behavior_t")),"adaptive_s":as_int(row.get("adaptive_s")),"adaptive_t":as_int(row.get("adaptive_t")),"sel_s":as_int(row.get("sel_s")),"sel_t":as_int(row.get("sel_t")),"elopement":as_int(row.get("elopement")),"noncompliance":as_int(row.get("noncompliance")),"para_level":as_text(row.get("para_level")),"stayed":as_text(row.get("stayed")).upper(),"notes":as_text(row.get("notes")),"attendance":as_text(row.get("attendance")),"staff":as_text(row.get("staff")),"source_type":"Verified extraction import","source_file":as_text(row.get("source_file")) or ext.name,"source_page":as_int(row.get("source_page")),"source_sheet":"","source_row":as_int(row.get("source_row")),"review_status":"Verified by user"})
                        errors=validate_rows(parsed)
                        st.markdown(f"**Preview: {len(parsed)} rows** for student code **{code.strip() or '(enter code above)'}**")
                        st.dataframe(pd.DataFrame(parsed),hide_index=True,use_container_width=True)
                        for e in errors: st.error(e)
                        if not code.strip(): st.warning("Button is grey because the Student name / code box at the top is empty. Type the name there, then the button will turn on.")
                        elif errors: st.warning("Button is grey because of the red error(s) above. Fix those rows in the Excel file and upload again.")
                        if st.button("Create student if needed + save rows",type="primary",disabled=bool(errors) or not code.strip() or not parsed):
                            existing=rows("SELECT * FROM students WHERE lower(name)=lower(?)",(code.strip(),))
                            if existing:
                                student_id=existing[0]['id']; created=False
                            else:
                                student_id=execute("INSERT INTO students(name,grade,case_manager,meeting_date,notes) VALUES(?,?,?,?,?)",(code.strip(),grade.strip(),"",date.today().isoformat(),"Created from verified extraction import. Initials/code only."))
                                created=True
                            for d in sorted({r['record_date'] for r in parsed}):
                                execute("DELETE FROM tracker_rows WHERE student_id=? AND record_date=? AND source_type='Verified extraction import'",(student_id,d))
                            for r in parsed:
                                execute(f"INSERT INTO tracker_rows(student_id,{','.join(FIELDS)}) VALUES(?,{','.join('?'*len(FIELDS))})",(student_id,*[r[f] for f in FIELDS]))
                            execute("INSERT INTO uploads(filename,uploaded_at,status,notes) VALUES(?,?,?,?)",(ext.name,datetime.now().isoformat(timespec='minutes'),"Verified extraction imported",f"{len(parsed)} rows for {code.strip()}"))
                            st.success(("Created student profile "+code.strip()+" and saved " if created else "Saved ")+f"{len(parsed)} rows. Select {code.strip()} in the left sidebar, then open Tracker charts for reports.")
                except Exception as e:
                    st.error(f"Could not read this extraction file: {e}")
        with tab_queue:
            queue=rows("SELECT * FROM uploads ORDER BY id DESC")
            if queue: st.dataframe(pd.DataFrame(queue),hide_index=True,use_container_width=True)
            else: st.info("No imports yet.")
            counts=rows("SELECT source_type,review_status,COUNT(*) n FROM tracker_rows WHERE student_id=? GROUP BY source_type,review_status",(active['id'],))
            if counts:
                st.markdown("#### Saved tracker rows by source")
                st.dataframe(pd.DataFrame(counts),hide_index=True,use_container_width=True)
