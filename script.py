from curl_cffi import requests
import os
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

with open("./archive.json", "r", encoding="utf-8") as f:
    CONFIG = f.read()

API = CONFIG["CONFIG"]["apiurl"]
config_flag = False

today = datetime.now(ZoneInfo("Asia/Shanghai")).date()

S = requests.Session(impersonate="chrome")
S.headers.update({
    "Accept": "application/json",
})

_csrf = None

def _post(data):
    data = {**data, "format": "json", "formatversion": "2"}
    r = S.post(API, data=data, timeout=30)
    if r.headers.get("cf-mitigated") == "challenge":
        raise RuntimeError("被 Cloudflare challenge")
    j = r.json()
    if "error" in j:
        raise RuntimeError(j["error"])
    return j

def login(username, botpassword):
    global _csrf
    r = S.get(API, params={"action": "query", "meta": "tokens",
                           "type": "login", "format": "json"})
    token = r.json()["query"]["tokens"]["logintoken"]
    j = _post({"action": "login", "lgname": username,
               "lgpassword": botpassword, "lgtoken": token})
    if j["login"]["result"] != "Success":
        raise RuntimeError(j["login"])
    r = S.get(API, params={"action": "query", "meta": "tokens", "format": "json"})
    _csrf = r.json()["query"]["tokens"]["csrftoken"]

def getPage(title):
    r = S.get(API, params={
        "action": "query", "prop": "revisions",
        "rvprop": "content|timestamp", "rvslots": "main",
        "titles": title, "format": "json", "formatversion": "2",
    }, timeout=30)
    if r.headers.get("cf-mitigated") == "challenge":
        raise RuntimeError("被 Cloudflare challenge")
    p = r.json()["query"]["pages"][0]
    if p.get("missing"):
        return None
    return p["revisions"][0]["slots"]["main"]["content"]

def writePage(title, text, summary):
    j = _post({"action": "edit", "title": title, "text": text,
               "summary": summary, "token": _csrf, "bot": "1", "maxlag": "5"})
    return j["edit"]

def getUserGroups(username):
    r = S.get(API, params={
        "action": "query",
        "list": "users",
        "ususers": username,
        "usprop": "groups",
        "format": "json",
        "formatversion": "2",
    }, timeout=30)
    if r.headers.get("cf-mitigated") == "challenge":
        raise RuntimeError("被 Cloudflare challenge")
    j = r.json()
    if "error" in j:
        raise RuntimeError(j["error"])
    users = j["query"]["users"]
    if not users or users[0].get("missing") is not None:
        return None  # 用户不存在
    return users[0].get("groups", [])

login(os.getenv("BOTNAME"), os.getenv("BOTPWD"))

logs = ""

# 获取页面源码
pagesource = {}
for p in list(CONFIG["PAGES"].keys()):
    pagesource[p] = getPage(CONFIG["CONFIG"]["base"].replace("{name}", p)).split("\n")

# 用户指令
for p in list(CONFIG["PAGES"].keys()):
    talksource = pagesource[p]
    newtalk = talksource
    talk_count = 0
    for i, t in enumerate(talksource):
        if re.match(r":@ArchiveBot 存档 .*", t):
            flag = False
            for c in talksource[i + 1:]:
                if not (c[0] == ":" and c[1] == ":" and c[2] != ":"):
                    break
                if re.match(r"^::收到！已记录存档，将于 .* 自动存档。 #.* —— \[\[用户:AutoArchiveBot\|AutoArchiveBot\]\]（\[\[用户讨论:AutoArchiveBot\|留言\]\]） .*$", c):
                    flag = True
                    break
                  
            if not flag:
                config_flag = True
                save = today + timedelta(days=5)
                CONFIG["PAGES"][p][CONFIG["MAX_ID"]] = [save.year, save.month, save.day]
                newtalk.insert(i + talk_count + 1, f"::收到！已记录存档，将于 {save.year}-{save.month}-{save.day} 自动存档。 #{CONFIG["MAX_ID"]} —— ~~~~")
                talk_count += 1
                logs += "\n" + f"[{save.year}-{save.month}-{save.day}] 新建存档#{CONFIG["MAX_ID"]}"
                CONFIG["MAX_ID"] += 1
              
        if re.match(":@ArchiveBot 取消存档 .*", t):
            save_id = -1
            for c in talksource[i + 1:]:
                if not (c[0] == ":" and c[1] == ":" and c[2] != ":"):
                    break
                if re.match("^::收到！已记录存档，将于 .* 自动存档。 #.* —— \[\[用户:AutoArchiveBot\|AutoArchiveBot\]\]（\[\[用户讨论:AutoArchiveBot\|留言\]\]） .*$", c):
                    save_id_temp = c.split("#")[1].split(" ")[0]
                    if save_id_temp > save_id:
                        save_id = save_id_temp
                    break
                  
            if save_id != -1 and save_id in list(CONFIG["PAGES"][p].keys()):
                config_flag = True
                del CONFIG["PAGES"][p][save_id]
                newtalk.insert(i + talk_count + 1, f"::收到！已取消记录存档。 —— ~~~~")
                talk_count += 1
                logs += "\n" + f"[{save.year}-{save.month}-{save.day}] 取消存档#{save_id}"

    if talk_count > 0:
        writePage(CONFIG["CONFIG"]["base"].replace("{name}", p), newtalk, "AutoArchiveBot 用户指令处理")

# 存档
for p, v in CONFIG["PAGES"].items():
    talksource = pagesource[p]
    for i, d in v.items():
        if today >= datetime(d[0], d[1], d[2]):
            
