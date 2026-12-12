from curl_cffi import requests
import os
import re
from datetime import datetime, date, timedelta
from zoneinfo import ZoneInfo
import json

# ============================================================
# 配置与全局
# ============================================================

with open("./archive.json", "r", encoding="utf-8") as f:
    CONFIG = json.loads(f.read())

with open("./log.txt", "r", encoding="utf-8") as f:
    logs = f.read()

API = CONFIG["CONFIG"]["apiurl"]
today = datetime.now(ZoneInfo("Asia/Shanghai")).date()

# MAX_ID 统一为 int
CONFIG["MAX_ID"] = int(CONFIG["MAX_ID"])

# 标题正则
TITLE_RE = re.compile(r"^==(?!=).*(?<!=)==$")
# 标识贴正则
MARK_RE = re.compile(
    r"^::收到！已记录存档，将于 .* 自动存档。 #(?P<id>\d+) —— "
    r"\[\[用户:AutoArchiveBot\|AutoArchiveBot\]\]"
    r"（\[\[用户讨论:AutoArchiveBot\|留言\]\]） .*$"
)
# 用户指令正则
CMD_ARCHIVE_RE = re.compile(r":@AutoArchiveBot 存档 .*")
CMD_CANCEL_RE = re.compile(r":@AutoArchiveBot 取消存档 .*")

S = requests.Session(impersonate="chrome")
S.headers.update({
    "Accept": "application/json",
    "User-Agent": "MemeWiki-AutoArchiveBot/1.0 (qiuqfeng@outlook.com)"
})

_csrf = None


# ============================================================
# 网络层
# ============================================================

def _post_once(data):
    data = {**data, "format": "json", "formatversion": "2"}
    r = S.post(API, data=data, timeout=30)
    if r.headers.get("cf-mitigated") == "challenge":
        raise RuntimeError("被 Cloudflare challenge")
    j = r.json()
    if "error" in j:
        err = j["error"]
        # 用异常携带 code，便于上层分类
        raise RuntimeError(f"API error: {err.get('code')}: {err.get('info')}")
    return j


def _post(data, label):
    """带分类重试的 POST。"""
    last = None
    for i in range(5):
        try:
            return _post_once(data)
        except RuntimeError as e:
            msg = str(e)
            last = e
            # challenge / 网络：退避重试
            if "challenge" in msg:
                print(f"{label} challenge，重试 {i}")
                continue
            # badtoken：刷新 CSRF 后重试一次
            if "badtoken" in msg or "notoken" in msg:
                print(f"{label} badtoken，刷新 CSRF")
                _refresh_csrf()
                data["token"] = _csrf
                continue
            # editconflict：交给 writePage 处理，不在这里重试
            if "editconflict" in msg:
                raise
            # 其他 API 错误：直接抛，不重试
            raise
        except Exception as e:
            last = e
            print(f"{label} 异常，重试 {i}: {e}")
    raise last


def _refresh_csrf():
    global _csrf
    r = S.get(API, params={"action": "query", "meta": "tokens", "format": "json"})
    if r.headers.get("cf-mitigated") == "challenge":
        raise RuntimeError("被 Cloudflare challenge")
    _csrf = r.json()["query"]["tokens"]["csrftoken"]


def login(username, botpassword):
    global _csrf
    r = S.get(API, params={"action": "query", "meta": "tokens",
                           "type": "login", "format": "json"})
    if r.headers.get("cf-mitigated") == "challenge":
        raise RuntimeError("被 Cloudflare challenge")
    token = r.json()["query"]["tokens"]["logintoken"]

    j = _post({"action": "login", "lgname": username,
               "lgpassword": botpassword, "lgtoken": token}, "login")
    if j["login"]["result"] != "Success":
        raise RuntimeError(j["login"])
    _refresh_csrf()


def _getPage_once(title):
    r = S.get(API, params={
        "action": "query", "prop": "revisions",
        "rvprop": "content|timestamp|ids", "rvslots": "main",
        "titles": title, "format": "json", "formatversion": "2",
    }, timeout=30)
    if r.headers.get("cf-mitigated") == "challenge":
        raise RuntimeError("被 Cloudflare challenge")
    p = r.json()["query"]["pages"][0]
    if p.get("missing"):
        return None
    rev = p["revisions"][0]
    return {
        "text": rev["slots"]["main"]["content"],
        "revid": rev["revid"],
        "title": p["title"],
    }


def getPage(title):
    last = None
    for i in range(5):
        try:
            return _getPage_once(title)
        except Exception as e:
            last = e
            print(f"getPage 重试 {i}: {e}")
    raise last


def writePage(title, text, summary, baserevid=None):
    """写页面；冲突时重读并重试一次。"""
    data = {"action": "edit", "title": title, "text": text,
            "summary": summary, "token": _csrf, "bot": "1", "maxlag": "5"}
    if baserevid is not None:
        data["baserevid"] = str(baserevid)
    try:
        j = _post(data, "writePage")
        return j["edit"]
    except RuntimeError as e:
        if "editconflict" not in str(e):
            raise
        # 冲突：重读最新版，用调用方提供的新内容重试一次
        print(f"writePage 冲突，重读 {title}")
        page = getPage(title)
        if page is None:
            raise
        data["baserevid"] = str(page["revid"])
        j = _post(data, "writePage(conflict retry)")
        return j["edit"]


# ============================================================
# 业务：用户指令
# ============================================================

def handle_commands(p, talksource):
    """处理页面 p 的用户指令，原地修改 talksource。返回是否有修改。"""
    edit_flag = False
    for i, t in enumerate(talksource):
        # 新建存档
        if CMD_ARCHIVE_RE.match(t):
            flag = False
            for c in talksource[i + 1:]:
                if not (c.startswith("::") and not c.startswith(":::")):
                    break
                if MARK_RE.match(c):
                    flag = True
                    break
            if not flag:
                edit_flag = True
                save = today + timedelta(days=5)
                save_id = CONFIG["MAX_ID"]
                CONFIG["PAGES"][p][str(save_id)] = [save.year, save.month, save.day]
                talksource.insert(
                    i + 1,
                    f"::收到！已记录存档，将于 {save.year}-{save.month}-{save.day} "
                    f"自动存档。 #{save_id} —— ~~~~"
                )
                logs_add(f"[{today.year}-{today.month}-{today.day}] 新建存档#{save_id}")
                CONFIG["MAX_ID"] += 1

        # 取消存档
        if CMD_CANCEL_RE.match(t):
            save_id = -1
            for c in talksource[i + 1:]:
                if not (c.startswith("::") and not c.startswith(":::")):
                    break
                m = MARK_RE.match(c)
                if m:
                    sid = int(m.group("id"))
                    if sid > save_id:
                        save_id = sid
                    break
            if save_id != -1 and str(save_id) in CONFIG["PAGES"][p]:
                edit_flag = True
                del CONFIG["PAGES"][p][str(save_id)]
                talksource.insert(i + 1, "::收到！已取消记录存档。 —— ~~~~")
                logs_add(f"[{today.year}-{today.month}-{today.day}] 取消存档#{save_id}")
    return edit_flag


# ============================================================
# 业务：存档
# ============================================================

def run_archive(p, talksource):
    """处理页面 p 的到期存档，原地修改 talksource，返回 (change, archivesource)。"""
    archive_title = CONFIG["CONFIG"]["archive"].replace("{name}", p)
    archive_page = getPage(archive_title)
    archivesource = archive_page["text"] if archive_page else ""
    archive_revid = archive_page["revid"] if archive_page else None

    change = False
    for key, d in list(CONFIG["PAGES"][p].items()):
        if today < date(d[0], d[1], d[2]):
            continue

        logs_add(f"[{today.year}-{today.month}-{today.day}] 存档#{key}")

        title_line = -1
        flag = False
        for ind, c in enumerate(talksource):
            if TITLE_RE.match(c):
                title_line = ind
            if MARK_RE.match(c) and f"#{key} " in c:
                flag = True
                break

        # 标识贴被删：清除记录，不重试
        if not flag:
            logs_add(
                f"[{today.year}-{today.month}-{today.day}][WARN] "
                f"存档#{key}跳过：标识贴已不存在，清除记录"
            )
            del CONFIG["PAGES"][p][key]
            continue

        # 标识在但找不到标题行：异常，保留记录下轮重试
        if title_line == -1:
            logs_add(
                f"[{today.year}-{today.month}-{today.day}][ERROR] "
                f"存档#{key}失败：找不到对应标题行"
            )
            continue

        # 找下一个二级标题的绝对索引
        end_abs = len(talksource)
        for ind in range(title_line + 1, len(talksource)):
            if TITLE_RE.match(talksource[ind]):
                end_abs = ind
                break

        change = True
        section = "\n".join(talksource[title_line:end_abs])
        archivesource = archivesource.rstrip() + "\n\n" + section
        del talksource[title_line:end_abs]
        del CONFIG["PAGES"][p][key]

    return change, archivesource, archive_revid


# ============================================================
# 日志
# ============================================================

def logs_add(line):
    global logs
    logs += "\n" + line


# ============================================================
# 入口
# ============================================================

def main():
    # 登录
    last = None
    for i in range(5):
        try:
            login(os.getenv("BOTNAME"), os.getenv("BOTPWD"))
            last = None
            break
        except Exception as e:
            last = e
            print(f"login 重试 {i}: {e}")
    if last:
        raise last

    # 读取所有页面（保存 revid，供 baserevid 用）
    pages = {}
    for p in CONFIG["PAGES"].keys():
        title = CONFIG["CONFIG"]["base"].replace("{name}", p)
        page = getPage(title)
        if page is None:
            print(f"页面不存在：{title}")
            continue
        pages[p] = page

    # 用户指令
    for p, page in pages.items():
        talksource = page["text"].split("\n")
        if handle_commands(p, talksource):
            page["text"] = "\n".join(talksource)
            writePage(
                CONFIG["CONFIG"]["base"].replace("{name}", p),
                page["text"],
                "AutoArchiveBot 用户指令处理",
                baserevid=page["revid"],
            )
            # 写成功后更新本地 revid（简化：重读一次）
            refreshed = getPage(CONFIG["CONFIG"]["base"].replace("{name}", p))
            if refreshed:
                pages[p] = refreshed

    # 存档
    for p, page in pages.items():
        talksource = page["text"].split("\n")
        change, archivesource, archive_revid = run_archive(p, talksource)
        if change:
            base_title = CONFIG["CONFIG"]["base"].replace("{name}", p)
            archive_title = CONFIG["CONFIG"]["archive"].replace("{name}", p)
            writePage(base_title, "\n".join(talksource),
                      "AutoArchiveBot 存档[1]", baserevid=page["revid"])
            writePage(archive_title, archivesource,
                      "AutoArchiveBot 存档[2]", baserevid=archive_revid)

    # 写回配置与日志
    with open("./archive.json", "w", encoding="utf-8") as f:
        f.write(json.dumps(CONFIG))
    with open("./log.txt", "w", encoding="utf-8") as f:
        f.write(logs)


if __name__ == "__main__":
    main()
