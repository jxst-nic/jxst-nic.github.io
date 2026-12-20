from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, request, send_from_directory, abort
from werkzeug.utils import secure_filename

BASE_DIR = Path(__file__).resolve().parent
MUSIC_DIR = BASE_DIR / "music"
BACKGROUND_VIDEO_DIR = BASE_DIR / "background_videos"
DATA_DIR = BASE_DIR / "data"
UPLOAD_DIR = DATA_DIR / "uploads"
MESSAGES_FILE = DATA_DIR / "messages.jsonl"
VIDEO_EXTENSIONS = {".mp4", ".webm", ".ogg", ".ogv", ".mov", ".m4v"}

ALLOWED_PAGE_FILES = {
    "index.html",
    "projects.html",
    "ideas.html",
    "about.html",
    "contact.html",
}

app = Flask(__name__, static_folder=None)
def ensure_dirs() -> None:
    DATA_DIR.mkdir(exist_ok=True)
    UPLOAD_DIR.mkdir(exist_ok=True)
    MUSIC_DIR.mkdir(exist_ok=True)
    BACKGROUND_VIDEO_DIR.mkdir(exist_ok=True)


def safe_rel(path: Path) -> str:
    return path.relative_to(BASE_DIR).as_posix()


@app.post("/api/contact")
def api_contact():
    request.max_content_length = 9_000_000
    ensure_dirs()

    name = (request.form.get("name") or "").strip()
    message = (request.form.get("message") or "").strip()

    if not name or not message:
        return jsonify({"ok": False, "error": "name and message are required"}), 400

    if len(name) > 80:
        return jsonify({"ok": False, "error": "name is too long"}), 400

    if len(message) > 1800:
        return jsonify({"ok": False, "error": "message is too long"}), 400

    if len(request.files.getlist("files")) > 8: abort(413)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    folder_name = f"{stamp}-{secrets.token_hex(8)}"
    message_upload_dir = UPLOAD_DIR / folder_name
    message_upload_dir.mkdir(parents=True, exist_ok=True)

    saved_files: list[dict[str, Any]] = []
    for file in request.files.getlist("files"):
        if not file or not file.filename:
            continue

        original_name = file.filename
        safe_name = secure_filename(original_name) or f"upload-{len(saved_files) + 1}"
        destination = message_upload_dir / safe_name

        counter = 1
        while destination.exists():
            destination = message_upload_dir / f"{destination.stem}-{counter}{destination.suffix}"
            counter += 1

        file.save(destination)
        saved_files.append(
            {
                "name": original_name,
                "saved_as": safe_rel(destination),
                "size": destination.stat().st_size,
                "url": "/" + safe_rel(destination),
            }
        )

    entry = {
        "id": folder_name,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "name": name,
        "message": message,
        "files": saved_files,
    }

    with MESSAGES_FILE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    return jsonify({"ok": True, "message": "saved locally", "entry": entry})


@app.get("/api/messages")
def api_messages():
    if not admin_ok(): abort(403)
    ensure_dirs()
    messages = []
    if MESSAGES_FILE.exists():
        for line in MESSAGES_FILE.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    messages.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    return jsonify({"messages": list(reversed(messages)), "count": len(messages)})


import io, os, re, secrets, sqlite3, hmac, hashlib
from flask import g, session, render_template, redirect, flash, Response
from bs4 import BeautifulSoup, Comment
from werkzeug.security import generate_password_hash, check_password_hash
from mutagen.mp3 import MP3
import pyotp, qrcode, qrcode.image.svg

DATA_DIR = Path(os.environ.get("NIC_DATA", DATA_DIR))
UPLOAD_DIR = DATA_DIR / "uploads"
MESSAGES_FILE = DATA_DIR / "messages.jsonl"
DATA_DIR.mkdir(exist_ok=True, parents=True)
KEY = DATA_DIR / "session.key"
if not KEY.exists():
    with KEY.open("xb") as f:
        f.write(secrets.token_bytes(32))
app.config.update(SECRET_KEY=KEY.read_bytes(), SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Strict", SESSION_COOKIE_NAME="nic_session",
    TRUSTED_HOSTS=["localhost","127.0.0.1"], MAX_CONTENT_LENGTH=525*1024**2)
DB = DATA_DIR / "studio.sqlite"
with sqlite3.connect(DB) as conn:
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY,v TEXT);
    CREATE TABLE IF NOT EXISTS passes(id INTEGER PRIMARY KEY AUTOINCREMENT, label TEXT, lookup TEXT UNIQUE, pw TEXT, remaining INTEGER, total INTEGER, revoked INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS logins(token TEXT PRIMARY KEY,access INTEGER,expires REAL);
    CREATE TABLE IF NOT EXISTS attempts(kind TEXT,stamp REAL);
    CREATE TABLE IF NOT EXISTS media(id TEXT PRIMARY KEY, name TEXT,kind TEXT, main INTEGER, private INTEGER, pos INTEGER);
    """)
    for folder,kind in [(MUSIC_DIR,"music"),(BACKGROUND_VIDEO_DIR,"video")]:
        for pos,file in enumerate(sorted(folder.glob("*"))):
            if file.is_file() and file.suffix.lower() in ({".mp3"} if kind=="music" else VIDEO_EXTENSIONS):
                conn.execute("INSERT OR IGNORE INTO media VALUES(?,?,?,1,1,?)",(safe_rel(file),file.name,kind,pos))
conn.close()

def db():
    if "db" not in g:
        g.db=sqlite3.connect(DB,timeout=10)
        g.db.row_factory=sqlite3.Row
    return g.db

@app.teardown_appcontext
def close_db(error):
    if "db" in g: g.db.close()

def one(sql,*args):
    return db().execute(sql,args).fetchone()

def get(k,default=None):
    row=one("SELECT v FROM settings WHERE k=?",k)
    return json.loads(row[0]) if row else default

def put(k,v):
    db().execute("INSERT OR REPLACE INTO settings VALUES(?,?)",(k,json.dumps(v)))

def active():
    return one("SELECT access FROM logins WHERE token=? AND expires>?",session.get("sid",""),time.time())

def admin_ok():
    row=active()
    return row and row[0]==0

def login(access):
    token=secrets.token_urlsafe(32)
    db().execute("DELETE FROM logins WHERE token=? OR expires<=?",(session.get("sid",""), time.time()))
    db().execute("INSERT INTO logins VALUES (?,?,?)",(token,access,time.time()+(3600 if access else 14400)))
    session.clear()
    session["sid"]=token

@app.before_request
def guard():
    if request.path=="/admin/upload" and not admin_ok(): abort(403)
    if request.path.startswith("/admin") and not request.path.startswith("/admin/upload"):
        request.max_content_length=2_000_000
    if request.method=="POST" and request.path=="/api/contact":
        if request.headers.get("Sec-Fetch-Site")=="cross-site": abort(403)
    if request.method=="POST" and request.path!="/api/contact":
        if request.path!="/admin/upload": request.max_content_length=2_000_000
        token=session.get("csrf")
        if not token or not hmac.compare_digest(token.encode(),(request.headers.get("X-CSRF") or request.form.get("csrf","")).encode()): abort(403)
    if request.path.startswith("/room/") and not active():
        if request.path.endswith(("/",".html")): return redirect("/enter")
        abort(403)

@app.after_request
def protect(r):
    r.headers.update({"Cache-Control":"private, no-store","X-Content-Type-Options":"nosniff","X-Frame-Options":"DENY","Referrer-Policy":"no-referrer"})
    if request.path.startswith(("/admin","/room","/enter")):
        r.headers["X-Robots-Tag"]="noindex, nofollow"
        if not request.path.startswith("/room"):
            r.headers["Content-Security-Policy"]="default-src 'self'; style-src 'self' 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
    return r

@app.context_processor
def common():
    return dict(csrf=session.setdefault("csrf",secrets.token_urlsafe(32)))

def password():
    return request.form.get("password","")[:256]

def totp_step(secret):
    code=request.form.get("otp","").strip()
    if not re.fullmatch("[0-9]{6}",code): return -1
    step=int(time.time()//30)
    for i in [step,step-1,step+1]:
        if hmac.compare_digest(pyotp.TOTP(secret).generate_otp(i),code): return i
    return -1

def throttle(kind):
    db().execute("BEGIN IMMEDIATE")
    db().execute("DELETE FROM attempts WHERE stamp<?",(time.time()-300,))
    if one("SELECT COUNT(*) FROM attempts WHERE kind=?",kind)[0]>=8:
        abort(429,"Zu viele Versuche. Bitte fünf Minuten warten.")
    db().execute("INSERT INTO attempts VALUES(?,?)",(kind,time.time()))
    db().commit()

@app.get("/admin/qr")
def qr():
    if get("owner") or session.get("setup")!=get("setup_id") or not get("seed"): abort(404)
    uri=pyotp.TOTP(get("seed")).provisioning_uri(name="Admin",issuer_name="Nicbytes")
    out=io.BytesIO()
    qrcode.make(uri,image_factory=qrcode.image.svg.SvgPathImage).save(out)
    return Response(out.getvalue(),mimetype="image/svg+xml")

@app.route("/admin",methods=["GET","POST"])
def admin():
    if admin_ok(): return dashboard()
    if request.remote_addr not in ("127.0.0.1","::1") and not get("owner"): abort(403)
    if not get("owner") and request.method=="GET":
        db().execute("BEGIN IMMEDIATE")
        if not get("owner"):
            if not get("seed") or session.get("setup")!=get("setup_id"): put("seed",pyotp.random_base32())
            session["setup"]=secrets.token_urlsafe()
            put("setup_id",session["setup"])
        db().commit()
    if request.method=="POST":
        throttle("admin")
        db().execute("BEGIN IMMEDIATE")
        owner=get("owner")
        step=totp_step(get("seed")) if get("seed") else -1
        valid=step>get("step",-1)
        if owner:
            valid=valid and check_password_hash(owner,password())
        else:
            valid=valid and bool(session.get("setup")) and session.get("setup")==get("setup_id") and len(password())>=12 and password()==request.form.get("confirm")
        if valid:
            if not owner: put("owner",generate_password_hash(password()))
            put("step",step)
            login(0)
            db().execute("DELETE FROM attempts WHERE kind='admin'")
            db().commit()
            return redirect("/admin")
        flash("Passwort oder Code ungültig. Verwende einen neuen Code.")
    return render_template("login.html",setup=not get("owner"),guest=False)

@app.post("/logout")
def logout():
    db().execute("DELETE FROM logins WHERE token=?",(session.get("sid",""),))
    db().commit()
    session.clear()
    return redirect("/")

def lookup(pw):
    return hmac.digest(app.secret_key,pw.encode(),"sha256").hex()

@app.route("/enter",methods=["GET","POST"])
def enter():
    if active(): return redirect("/room/")
    if not get("enabled"): abort(404)
    if request.method=="POST":
        throttle("guest")
        db().execute("BEGIN IMMEDIATE")
        row=one("SELECT * FROM passes WHERE lookup=? AND revoked=0 AND remaining>0",lookup(password()))
        if row and get("enabled") and check_password_hash(row["pw"],password()):
            db().execute("UPDATE passes SET remaining=remaining-1 WHERE id=?",(row["id"],))
            login(row["id"])
            db().commit()
            return redirect("/room/")
        flash("Zugang ungültig oder aufgebraucht.")
    return render_template("login.html",guest=True,setup=False)

PAGES={"index.html":"Start","about.html":"Über mich","projects.html":"Projekte","ideas.html":"Ideen","contact.html":"Kontakt"}
def document(area,page):
    soup=BeautifulSoup((BASE_DIR/page).read_text(encoding="utf8"),"html.parser")
    fields=[n for root in [soup.title,soup.header,soup.main] for n in root.find_all(string=True)
            if n.strip() and not isinstance(n,Comment) and n.parent.name not in ("script","style") and n.parent.get("id") not in ("presence-state","nav-toggle")]
    original=[str(n).strip() for n in fields]
    values=get(area+page,{})
    for i,n in enumerate(fields):
        if str(i) in values: n.replace_with(values[str(i)])
    return soup,original,values

def cards(area,name):
    return get(area+name,json.loads((BASE_DIR/"content"/name).read_text(encoding="utf8")))

def config(area):
    return {"volume":5,"autoplay":True,"ordered":False,"discord":"587959801645105152","accent":"#00e5ff" if area=="main" else "#ffabd9","brand":"Nicbytes" if area=="main" else "Softspace",**get(area+"config",{})}

@app.get("/")
@app.get("/room/")
@app.get("/<filename>")
@app.get("/room/<filename>")
def page_view(filename="index.html"):
    if filename in {"script.js","style.css","mobile.css","dot-ping.css","contact-config.js"}:
        return send_from_directory(BASE_DIR,filename)
    if filename not in PAGES: abort(404)
    private=request.path.startswith("/room/")
    area="private" if private else "main"
    soup,_,_=document(area,filename)
    c=config(area)
    soup.body["data-server"]="local"
    soup.body["data-volume"]=str(c["volume"]/100)
    soup.body["data-ordered"]=str(int(c["ordered"]))
    soup.body["data-autoplay"]=str(int(c["autoplay"]))
    soup.body["data-discord"]=c["discord"]
    soup.select_one(".brand-text").string=c["brand"]
    soup.title.string=soup.title.get_text().replace("Nicbytes",c["brand"])
    soup.body["style"]="--cyan:"+c["accent"]
    style=soup.new_tag("style")
    style.string="body .brand-mark,body .primary,body .music-controls .play{background:linear-gradient(115deg,var(--cyan),#c0abff)} body .active{color:var(--cyan)} body[data-private]::before{background:linear-gradient(125deg,#2c112ed9,#211b44ba)!important} body[data-private] .hero h1 span{color:var(--cyan);-webkit-text-fill-color:var(--cyan)}"
    soup.head.append(style)
    for a in soup.select(".discord-link"): a["href"]="https://discord.com/users/"+c["discord"]
    for source in soup.select("video source"): source.decompose()
    if private:
        soup.body["data-private"]="1"
        form=soup.new_tag("form",method="post",action="/logout")
        form.append(soup.new_tag("input",attrs={"type":"hidden","name":"csrf","value":session.setdefault("csrf",secrets.token_urlsafe())}))
        button=soup.new_tag("button",attrs={"class":"button ghost"})
        button.string="Leave"
        form.append(button)
        soup.nav.append(form)
        if admin_ok():
            link=soup.new_tag("a",href="/admin?area=private")
            link.string="Admin"
            soup.nav.append(link)
    elif get("enabled"): soup.body["data-taps"]=str(get("taps",5))
    return str(soup)

@app.get("/room/check")
def check(): return "",204

@app.get("/content/<name>")
@app.get("/room/content/<name>")
def content(name):
    if name not in ("tracks.json","projects.json","ideas.json"): abort(404)
    return jsonify(cards("private" if request.path.startswith("/room/") else "main",name))

def library(area,kind):
    return db().execute("SELECT * FROM media WHERE kind=? ORDER BY pos,name",(kind,)).fetchall()

@app.get("/api/<kind>")
@app.get("/room/api/<kind>")
def playlist(kind):
    if kind not in ("music","background-videos"): abort(404)
    area="private" if request.path.startswith("/room/") else "main"
    music=kind=="music"
    result=[dict(src="media/"+r["id"],name=r["name"]) for r in library(area,"music" if music else "video") if r[area]]
    return jsonify({"tracks" if music else "videos":result,"count":len(result)})

@app.get("/media/<path:key>")
@app.get("/room/media/<path:key>")
@app.get("/admin/media/<path:key>")
def serve_media(key):
    item=one("SELECT * FROM media WHERE id=?",key)
    area="private" if request.path.startswith("/room/") else "main"
    if not item or not (admin_ok() if request.path.startswith("/admin/") else item[area]): abort(404)
    if key.startswith("uploads/"): return send_from_directory(DATA_DIR/"library",key[8:])
    return send_from_directory(BASE_DIR,key)

@app.get("/data/uploads/<path:key>")
def attachment(key):
    if not admin_ok(): abort(403)
    return send_from_directory(UPLOAD_DIR,key,as_attachment=True,mimetype="application/octet-stream")
TABS={"pages":"Seiten","media":"Medien","settings":"Design & Player","access":"Zugänge","inbox":"Postfach","account":"Sicherheit"}

def number(key,lo,hi):
    try: return min(hi,max(lo,int(request.form.get(key,lo))))
    except ValueError: return lo

def dashboard():
    area="private" if request.args.get("area")=="private" else "main"
    page=request.args.get("page","index.html")
    tab=request.args.get("tab","pages")
    if page not in PAGES or tab not in TABS: abort(404)
    soup,fields,values=document(area,page)
    name=page.replace(".html",".json") if page in ("ideas.html","projects.html") else None
    if request.method=="POST":
        f=request.form
        action=f.get("action")
        result="Gespeichert"
        if action=="text":
            put(area+page,{str(i):f.get("t"+str(i),"").strip()[:3000] for i in range(len(fields)) if f.get("t"+str(i),"").strip()})
            if name:
                items=[]
                for title,desc,tags in zip(f.getlist("title"),f.getlist("desc"),f.getlist("tags")):
                    if title.strip(): items.append(dict(title=title.strip()[:150],description=desc[:2000],tags=[t.strip() for t in tags.split(",") if t.strip()]))
                put(area+name,items)
        elif action=="reset":
            db().execute("DELETE FROM settings WHERE k IN (?,?)",(area+page,area+(name or page)))
        elif action=="settings":
            if not re.fullmatch("#[0-9a-fA-F]{6}",f["accent"]) or not re.fullmatch("[0-9]{16,21}",f["discord"]): abort(400)
            put(area+"config",dict(brand=f["brand"].strip()[:36],volume=number("volume",0,100),ordered="ordered" in f,autoplay="autoplay" in f,discord=f["discord"],accent=f["accent"]))
        elif action=="entrance":
            enabled="enabled" in f
            put("enabled",enabled)
            put("taps",number("taps",3,12))
            if not enabled: db().execute("DELETE FROM logins WHERE access<>0")
        elif action=="pass":
            pw=password()
            if len(pw)<10 or check_password_hash(get("owner"),pw):
                result="Bitte ein eigenes Gastpasswort mit mindestens 10 Zeichen wählen."
            else:
                n=number("limit",1,10000)
                if not db().execute("INSERT OR IGNORE INTO passes(label,lookup,pw,remaining,total) VALUES(?,?,?,?,?)",(f["label"][:80],lookup(pw),generate_password_hash(pw),n,n)).rowcount:
                    result="Dieses Passwort wurde bereits vergeben."
        elif action=="revoke":
            db().execute("UPDATE passes SET revoked=1 WHERE id=?",(f["id"],))
            db().execute("DELETE FROM logins WHERE access=? AND access>0",(f["id"],))
        elif action=="media":
            for key in f.getlist("key"):
                db().execute("UPDATE media SET "+area+"=?,pos=? WHERE id=?",("on_"+key in f,number("pos_"+key,0,9999),key))
        elif action=="remove":
            key=f["id"]
            if key.startswith("uploads/") and one("SELECT id FROM media WHERE id=?",key):
                (DATA_DIR/"library"/Path(key).name).unlink(missing_ok=True)
                db().execute("DELETE FROM media WHERE id=?",(key,))
        elif action=="account":
            step=totp_step(get("seed"))
            if step>get("step",-1) and check_password_hash(get("owner"),f["current"]) and len(password())>=12 and password()==f["confirm"]:
                put("owner",generate_password_hash(password()))
                put("step",step)
                db().execute("DELETE FROM logins")
                login(0)
            else: result="Passwort oder Code ungültig. Bitte einen frischen Code verwenden."
        else: abort(400)
        db().commit()
        flash(result)
        return redirect(request.full_path)
    return render_template("admin.html",area=area,page=page,pages=PAGES,tabs=TABS,tab=tab,
        fields=fields,values=values,config=config(area),rows=cards(area,name) if name else None,
        passes=db().execute("SELECT id,label,remaining,total,revoked FROM passes ORDER BY id DESC").fetchall(),
        media={k:library(area,k) for k in ["music","video"]},enabled=get("enabled",False),taps=get("taps",5),
        messages=api_messages().get_json()["messages"] if tab=="inbox" else [])

@app.post("/admin/upload")
def upload():
    if not admin_ok(): abort(403)
    area="private" if request.args.get("area")=="private" else "main"
    dest=DATA_DIR/"library"
    dest.mkdir(exist_ok=True)
    for file in request.files.getlist("files"):
        name=Path(file.filename or "").name
        ext=Path(name).suffix.lower()
        if ext not in (".mp3",".webm",".mp4"):
            flash("Unbekanntes Format: "+name)
            continue
        key=secrets.token_hex(16)+ext
        target=dest/key
        file.save(target)
        try:
            if ext==".mp3":
                if MP3(target).info.length<=0: raise ValueError()
            else:
                with target.open("rb") as stream: head=stream.read(32)
                if not (head[4:8]==b"ftyp" if ext==".mp4" else head.startswith(bytes.fromhex("1a45dfa3"))): raise ValueError()
        except Exception:
            target.unlink(missing_ok=True)
            flash("Ungültige Mediendatei: "+name)
            continue
        db().execute("INSERT INTO media VALUES(?,?,?,?,?,?)",("uploads/"+key,name[:180],"music" if ext==".mp3" else "video",area=="main",area=="private",100))
        db().commit()
        flash("Hochgeladen: "+name)
    return redirect("/admin?tab=media&area="+area)

@app.errorhandler(413)
def too_large(error):
    return "Upload zu groß. Bitte kleinere Dateien auswählen.",413

if __name__=="__main__":
    from waitress import serve
    serve(app,host="127.0.0.1",port=5000,max_request_body_size=526*1024**2)
