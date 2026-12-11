from curl_cffi import requests
import os
import re
from datetime import datetime, date, timedelta
from zoneinfo import ZoneInfo
import json

with open("./archive.json", "r", encoding="utf-8") as f:
    CONFIG = json.loads(f.read())

with open("./log.txt", "r", encoding="utf-8") as f:
    logs = f.read()

API = CONFIG["CONFIG"]["apiurl"]

today = datetime.now(ZoneInfo("Asia/Shanghai")).date()

S = requests.Session(impersonate="chrome")
S.headers.update({
    "Accept": "application/json",
})

_csrf = None

def __post(data):
    data = {**data, "format": "json", "formatversion": "2"}
    r = S.post(API, data=data, timeout=30)
    if r.headers.get("cf-mitigated") == "challenge":
        raise RuntimeError("被 Cloudflare challenge")
    j = r.json()
    if "error" in j:
        raise RuntimeError(j["error"])
    return j

def _post(data):
    for i in range(5):
        try:
            return __post(data)
        except:
            print("重试：" + str(i))
        else:
            break

def login(username, botpassword):
    global _csrf
    r = S.get(API, params={"action": "query", "meta": "tokens",
                           "type": "login", "format": "json"})
    if r.headers.get("cf-mitigated") == "challenge":
        raise RuntimeError("被 Cloudflare challenge")
    token = r.json()["query"]["tokens"]["logintoken"]
    j = _post({"action": "login", "lgname": username,
               "lgpassword": botpassword, "lgtoken": token})
    if j["login"]["result"] != "Success":
        raise RuntimeError(j["login"])
    r = S.get(API, params={"action": "query", "meta": "tokens", "format": "json"})
    if r.headers.get("cf-mitigated") == "challenge":
        raise RuntimeError("被 Cloudflare challenge")
    _csrf = r.json()["query"]["tokens"]["csrftoken"]

def _getPage(title):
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

def getPage(title):
    for i in range(5):
        try:
            return _getPage(title)
        except:
            print("重试：" + str(i))
        else:
            break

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

for i in range(5):
    try:
        login(os.getenv("BOTNAME"), os.getenv("BOTPWD"))
    except:
        print("重试：" + str(i))
    else:
        break

# 获取页面源码
pagesource = {}
for p in list(CONFIG["PAGES"].keys()):
    pagesource[p] = getPage(CONFIG["CONFIG"]["base"].replace("{name}", p)).split("\n")

# 用户指令
for p in list(CONFIG["PAGES"].keys()):
    talksource = pagesource[p]
    edit_flag = False
    for i, t in enumerate(talksource):
        if re.match(r":@AutoArchiveBot 存档 .*", t):
            flag = False
            for c in talksource[i + 1:]:
                if not (c[0] == ":" and c[1] == ":" and c[2] != ":"):
                    break
                if re.match(r"^::收到！已记录存档，将于 .* 自动存档。 #.* —— \[\[用户:AutoArchiveBot\|AutoArchiveBot\]\]（\[\[用户讨论:AutoArchiveBot\|留言\]\]） .*$", c):
                    flag = True
                    break
                  
            if not flag:
                edit_flag = True
                save = today + timedelta(days=5)
                CONFIG["PAGES"][p][CONFIG["MAX_ID"]] = [save.year, save.month, save.day]
                talksource.insert(i + 1, f"::收到！已记录存档，将于 {save.year}-{save.month}-{save.day} 自动存档。 #{CONFIG["MAX_ID"]} —— ~~~~")
                logs += "\n" + f"[{save.year}-{save.month}-{save.day}] 新建存档#{CONFIG["MAX_ID"]}"
                CONFIG["MAX_ID"] += 1
              
        if re.match(r":@AutoArchiveBot 取消存档 .*", t):
            save_id = -1
            for c in talksource[i + 1:]:
                if not (c[0] == ":" and c[1] == ":" and c[2] != ":"):
                    break
                if re.match(r"^::收到！已记录存档，将于 .* 自动存档。 #.* —— \[\[用户:AutoArchiveBot\|AutoArchiveBot\]\]（\[\[用户讨论:AutoArchiveBot\|留言\]\]） .*$", c):
                    save_id_temp = c.split("#")[1].split(" ")[0]
                    if save_id_temp > save_id:
                        save_id = save_id_temp
                    break
                  
            if save_id != -1 and save_id in list(CONFIG["PAGES"][p].keys()):
                edit_flag = True
                del CONFIG["PAGES"][p][save_id]
                talksource.insert(i + 1, f"::收到！已取消记录存档。 —— ~~~~")
                logs += "\n" + f"[{save.year}-{save.month}-{save.day}] 取消存档#{save_id}"

    if edit_flag:
        writePage(CONFIG["CONFIG"]["base"].replace("{name}", p), "\n".join(talksource), "AutoArchiveBot 用户指令处理")

# 存档
for p, v in CONFIG["PAGES"].items():
    talksource = pagesource[p]
    archivesource = getPage(CONFIG["CONFIG"]["archive"].replace("{name}", p))
    change = False
    vi = list(v.items())
    for i, d in vi:
        if today >= date(d[0], d[1], d[2]):
            logs += "\n" + f"[{today.year}-{today.month}-{today.day}] 存档#{i}"
            title_line = -1
            end_line = -1
            flag = False
            for ind, c in enumerate(talksource):
                if re.match(r"==.*==", c):
                    title_line = ind
                if re.match(fr"^::收到！已记录存档，将于 .* 自动存档。 #{i} —— \[\[用户:AutoArchiveBot\|AutoArchiveBot\]\]（\[\[用户讨论:AutoArchiveBot\|留言\]\]） .*$", c):
                    flag = True
                    break
            if flag and title_line != -1:
                change = True
                for ind, c in enumerate(talksource[title_line + 1:]):
                    if re.match(r"==.*==", c):
                        end_line = ind
                archivesource += "\n\n" + talksource[title_line:end_line]
                for _ in range(title_line, end_line):
                    del talksource[title_line]
            else:
                logs += "\n" + f"[{today.year}-{today.month}-{today.day}][ERROR] 存档#{i}失败：未找到留言"
            del CONFIG["PAGES"][p][str(i)]
    if change:
        writePage(CONFIG["CONFIG"]["base"].replace("{name}", p), "\n".join(talksource), "AutoArchiveBot 存档[1]")
        writePage(CONFIG["CONFIG"]["archive"].replace("{name}", p), "\n".join(archivesource), "AutoArchiveBot 存档[2]")

with open("./archive.json", "w", encoding="utf-8") as f:
    f.write(json.dumps(CONFIG))

with open("./log.txt", "w", encoding="utf-8") as f:
    f.write(logs)
