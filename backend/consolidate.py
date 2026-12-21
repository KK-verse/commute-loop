"""One-time reconciliation of the reviewed local snapshots. Never update a source or replace a target."""
from pathlib import Path
import json
import sqlite3
import tempfile
from contextlib import closing


def require(condition, message):
    if not condition:
        raise ValueError(message)


def readonly(path):
    db = sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    return db


def validate(db):
    require(db.execute("PRAGMA integrity_check").fetchone()[0]=="ok","Integrity check failed")
    require(not db.execute("PRAGMA foreign_key_check").fetchall(),"Missing relationship")
    for sql in (
        "SELECT commuter_id FROM trip_instances GROUP BY commuter_id,travel_date,direction HAVING count(*)>1",
        "SELECT commuter_id FROM commute_requests WHERE status='active' GROUP BY commuter_id HAVING count(*)>1",
        "SELECT g.id FROM match_groups g JOIN vehicles v ON v.id=g.vehicle_id WHERE g.capacity_used>v.permitted_passenger_capacity OR g.driver_id!=v.driver_id",
        "SELECT g.id FROM match_groups g JOIN match_participants p ON p.match_group_id=g.id JOIN users u ON u.id=p.commuter_id WHERE u.is_demo!=g.is_demo",
        "SELECT g.id FROM match_groups g JOIN driver_profiles d ON g.driver_id=d.id JOIN users u ON u.id=d.user_id WHERE u.is_demo!=g.is_demo",
        "SELECT match_group_id FROM fare_calculations GROUP BY match_group_id HAVING round(sum(share_inr)-max(total_fare_inr),2)!=0",
        "SELECT * FROM otp_codes", "SELECT * FROM auth_sessions",
    ):
        require(db.execute(sql).fetchone() is None,"Inconsistent consolidated data")


def tables(db):
    return dict(db.execute("SELECT name,sql FROM sqlite_schema WHERE type='table'"))


def reconcile(older,latest,out):
    schema=tables(latest)
    require(tables(older)=={k:v for k,v in schema.items() if k!="ride_executions"},"Schema changed")
    for ddl in schema.values():
        out.execute(ddl)
    for ddl, in latest.execute("SELECT sql FROM sqlite_schema WHERE type='index' AND sql IS NOT NULL"):
        out.execute(ddl)
    out.execute("""CREATE TABLE migration_archive (
        source_table TEXT, source_id TEXT, user_id TEXT REFERENCES users(id),
        original_row TEXT NOT NULL, PRIMARY KEY(source_table,source_id))""")
    def insert(t,row):
        out.execute(f"INSERT INTO {t} VALUES ("+",".join("?" for _ in row)+")",tuple(row.values()))
    for t in schema.keys()-{"auth_sessions","otp_codes"}:
        for r in latest.execute("SELECT * FROM "+t):
            insert(t,dict(r))
    ids={}
    shared=set()
    for u in older.execute("select * from users"):
        peer=out.execute("select * from users where phone=?",(u["phone"],)).fetchone()
        if peer:
            require(peer["phone_verified"] and u["phone_verified"] and all(peer[k]==u[k] for k in
                    ("role","is_demo","is_active","email","full_name","onboarding_complete")), "Identity conflict")
            shared.add(u["id"])
            ids[u["id"]]=peer["id"]
        else:
            insert("users",dict(u))
    require(len(shared)==7,"Changed overlap. Review identities.")
    conflicts=set()
    for r in older.execute("select * from commute_requests"):
        uid=r["commuter_id"]
        if uid not in shared:
            continue
        peer=out.execute("select * from commute_requests where commuter_id=?",(ids[uid],)).fetchone()
        require(peer and r["is_demo"] and peer["is_demo"],"Unreviewed regular overlap")
        for key in ("home_location_id","office_location_id"):
            q="select label,latitude,longitude,pickup_latitude,pickup_longitude from saved_locations where id=?"
            if tuple(older.execute(q,(r[key],)).fetchone())!=tuple(out.execute(q,(peer[key],)).fetchone()):
                conflicts.add(uid)
    require(len(conflicts)==3,"Route conflicts changed. Review required.")
    order="commuter_profiles driver_profiles commute_preferences vehicles saved_locations commute_requests recurring_plans trip_instances".split()
    keys=dict(commuter_profiles=["user_id"],driver_profiles=["user_id"],commute_preferences=["user_id"],
              vehicles=["driver_id"],saved_locations=["user_id","kind"],commute_requests=["commuter_id"],
              recurring_plans=["request_id","direction"],trip_instances=["plan_id","travel_date"])
    for t in order+sorted(tables(older).keys()-set(order)-{"users","auth_sessions","otp_codes"}):
        for src in older.execute("select * from "+t):
            row=dict(src)
            uid=row.get("commuter_id",row.get("user_id"))
            if uid in conflicts and t in ("saved_locations","commute_requests","recurring_plans","trip_instances"):
                require(not row.get("match_group_id") and row.get("status","active") in ("active","MATCHING"),
                        "Cannot archive assigned trips")
                out.execute("insert into migration_archive values (?,?,?,?)",(t,row["id"],ids[uid],json.dumps(row)))
                continue
            for fk in older.execute("pragma foreign_key_list("+t+")"):
                key=fk["from"]
                row[key]=ids.get(row[key],row[key])
            if t=="admin_actions":
                row["target_id"]=ids.get(row["target_id"],row["target_id"])
            if t in keys:
                where=" AND ".join(k+"=?" for k in keys[t])
                peer=out.execute(f"select * from {t} where "+where,tuple(row[k] for k in keys[t])).fetchone()
                if peer:
                    ignore={"id","created_at","updated_at"}
                    if t=="recurring_plans":
                        ignore.update(("start_date","generated_until"))
                        out.execute("update recurring_plans set start_date=min(start_date,?) where id=?",(row["start_date"],peer["id"]))
                    if t=="trip_instances":
                        require(row["status"]=="MATCHING" and row["match_group_id"] is None,"Overlapping assignment")
                    require(all(v==peer[k] for k,v in row.items() if k not in ignore),"Unresolved overlap in "+t)
                    ids[src["id"]]=peer["id"]
                    continue
            insert(t,row)
    validate(out)


def merge(backup,target):
    require(not target.exists(),"Target already exists")
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        staged=Path(temp)/"merge.db"
        with closing(readonly(backup/"five-fare-preview.db")) as a, closing(readonly(backup/"ride-sandbox.db")) as b, closing(sqlite3.connect(staged)) as db:
            db.row_factory=sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("PRAGMA defer_foreign_keys=ON")
                reconcile(a,b,db)
        with closing(readonly(staged)) as check:
            validate(check)
        # Atomic no-overwrite publication on the same volume.
        if __import__("os").name=="nt":
            staged.rename(target)
        else:
            target.hardlink_to(staged)


if __name__=="__main__":
    merge(Path("work/backups/20261219-155220"),Path("work/commuteloop-phase7.db"))
