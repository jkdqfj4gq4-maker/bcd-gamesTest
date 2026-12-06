#!/usr/bin/env python3
"""ghp 2 - a small GitHub tool for a-Shell (Python standard library only).

First time:   python3 ghp.py setup
Repo files:
  ls [dir]                         list a folder
  cat <repo-path>                  print a text file
  get <repo-path> [local]          download a file
  put <local> <repo-path> [-m]     upload a file or whole folder (skips unchanged files)
  edit <repo-path> --find A --replace B [--regex] [--all] [--dry]
  mv <old> <new>                   move/rename a file
  rm <repo-path>                   delete a file
  runinfo [run-id]                 save a run's jobs, step times and errors to ONE .txt (+ full log .gz) to send Claude
  repomap [--glob '*.c'] [--out F]  whole repo -> ONE txt: submodules, folders, types, biggest files, full tree (+ file contents with --glob)
  skipchecks [workflow] [--all] [--dry]  add a 'skip the slow checks' tick-box to build-ipa.yml (7 slow steps; --all = every safe 'Check ...' step)
  stash <folder> <file>... [--put]  make a folder (any name) and copy files into it; --move removes the originals, --put also uploads to the repo
  steplog <run-id|url> <step words> [-n 60] [--grep T]  print ONE step's log (saved to steplog-*.txt)
  grep <text> [--glob '*.c'] [-C 2] [-i] [--regex]  search the whole repo, saved to grep-*.txt
  show <path> <from> [to]   print numbered lines of a repo file
  apply <patcher.py> <repo-path> [-y] [-m]  fetch a repo file, run a patcher on it, show diff, commit the result
  report [run-id] [--dir NAME] [--put] [--no-repomap]  ONE command: runinfo + skip check + repomap into a new folder
  share <file>...                  put logs where Claude can read them (shared/ folder; big ones gzipped)
  log [path] [-n 10]               recent commits
  extract <zip> '<glob>' [--out DIR] [--put <repo-dir>]
BIG files (over ~95 MB, up to 2 GB each) go through Releases, not the repo:
  release <tag> <local>...         upload files as release assets (creates the release)
  releases [tag]                   list releases, or the assets of one tag
  rget <tag> <asset-name> [local]  download a release asset (streamed to disk)
  rrm <tag> [asset-name]           delete one asset, or the whole release
  split <file> [--mb 90]           cut a big file into .part001, .part002 ... pieces
  join <first-part-or-prefix> [out] glue the pieces back together
Actions:
  run <workflow-file> [--ref main] start a workflow
  runs [-n 5]                      recent workflow runs
  artifacts <run-id> [--get NAME]  list or download a run's artifacts

SHORTCUTS (everything is fuzzy): type a few letters, exact name always wins, else
prefix, else contains, else letters-in-order. One match = it just goes. Several matches =
a list; press its key (q w e r t y u i o p a s d f g h j k l z x c v b n m) + Enter.
Works for commands (ru), workflows (run bui), repo files (cat wf), releases, assets, artifacts.
Aliases: l=ls c=cat g=get p=put e=edit x=extract r=run rs=runs a=artifacts
  run [name] [-w]                  start a workflow; -w waits and shows the result
  wire release <workflow> <tag> <asset> [--to DIR]   add a "download from release" step
  wire join <workflow> <file> [--job J] [--first]    add a "rejoin .partNNN pieces" step
       (inserts ONE step, touches nothing else, shows the diff, asks before committing; -y skips
        the question, --dry only shows. Safe to repeat: it will not add the same step twice.)
  artifacts [run-id] [--get [name]] default: the latest run

Options anywhere: --repo owner/name  --branch name
Token: use a fine-grained token limited to the repo (Contents r/w; Workflows r/w for
.github/workflows; Actions r/w for run/artifacts). Short expiry. Delete it when done.
"""
import argparse, base64, datetime, difflib, fnmatch, glob, gzip, hashlib, json, os, re, sys, time
import urllib.error, urllib.parse, urllib.request, zipfile

CONF = os.path.join(os.path.expanduser("~"), "Documents", ".ghp.json")
API = os.environ.get("GHP_API", "https://api.github.com")
UPLOADS = os.environ.get("GHP_UPLOADS", "https://uploads.github.com")
MAX_BYTES = 95 * 1024 * 1024
CHUNK = 1024 * 1024


def die(msg):
    sys.exit("ghp: " + msg)


def load_conf():
    try:
        return json.load(open(CONF))
    except (OSError, ValueError):
        return {}


def mb(n):
    return f"{n / 1e6:.1f} MB"


KEYS = "qwertyuiopasdfghjklzxcvbnm"


def subseq(q, s):
    it = iter(s)
    return all(c in it for c in q)


def rank(q, items, key):
    """exact > prefix > contains > letters-in-order. Returns the first tier that hits."""
    ql = q.lower()
    if not ql:
        return list(items)
    tiers = (lambda n: n == ql, lambda n: n.startswith(ql),
             lambda n: ql in n, lambda n: subseq(ql, n))
    for t in tiers:
        hit = [i for i in items if t(key(i).lower())]
        if hit:
            return hit
    return []


def choose(what, q, hits, label):
    if len(hits) == 1:
        return hits[0]
    if not sys.stdin.isatty():
        die(f"{len(hits)} {what}s match '{q}':\n  " + "\n  ".join(label(h) for h in hits[:26]))
    shown = hits[:len(KEYS)]
    print(f"{len(hits)} {what}s match '{q}'. Press a key, then Enter (just Enter cancels):")
    for k, h in zip(KEYS, shown):
        print(f"  {k}  {label(h)}")
    if len(hits) > len(shown):
        print(f"  ...{len(hits) - len(shown)} more not shown; type more letters to narrow it")
    while True:
        c = input("> ").strip().lower()
        if not c:
            die("cancelled")
        if len(c) == 1 and c in KEYS[:len(shown)]:
            return shown[KEYS.index(c)]
        print("  not one of the keys above")


def pick(what, q, items, *keys, label=None):
    """Fuzzy-pick one of items. keys: functions giving the text to match (tried in order)."""
    hits = []
    for k in keys:
        hits = rank(q, items, k)
        if hits:
            break
    if not hits:
        die(f"no {what} matches '{q}'")
    return choose(what, q, hits, label or keys[0])


COMMANDS = ["setup", "forget", "ls", "cat", "get", "put", "edit", "rm", "mv", "log", "extract",
            "release", "releases", "rget", "rrm", "split", "join", "run", "runs", "artifacts", "wire", "share", "runinfo", "repomap", "skipchecks", "stash", "report", "steplog", "apply", "grep", "show"]
ALIAS = {"l": "ls", "c": "cat", "g": "get", "p": "put", "e": "edit", "x": "extract",
         "r": "run", "rs": "runs", "a": "artifacts", "w": "wire", "s": "show"}


def expand_command(argv):
    """Let `ghp ru` mean run/runs (asks), `ghp r bui` mean run bui."""
    i = 0
    while i < len(argv):
        if argv[i] in ("--repo", "--branch"):
            i += 2
            continue
        if argv[i].startswith("-"):
            i += 1
            continue
        t = argv[i]
        if t not in COMMANDS:
            t = ALIAS.get(t) or pick("command", t, COMMANDS, lambda c: c)
        return argv[:i] + [t] + argv[i + 1:]
    return argv


class NoAuthRedirect(urllib.request.HTTPRedirectHandler):
    """Downloads redirect to S3/CDN; the GitHub token must not follow."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        r = super().redirect_request(req, fp, code, msg, headers, newurl)
        if r is not None:
            r.headers.pop("Authorization", None)
            r.unredirected_hdrs.pop("Authorization", None)
        return r


OPENER = urllib.request.build_opener(NoAuthRedirect)


class Gh:
    def __init__(self, repo, token, branch=None):
        if not repo or "/" not in repo:
            die("no repo set. Run: python3 ghp.py setup  (or pass --repo owner/name)")
        if not token:
            die("no token. Run: python3 ghp.py setup  (or set GITHUB_TOKEN)")
        self.repo, self.token = repo, token
        self.branch = branch or self.call("GET", "")["default_branch"]

    def _open(self, method, url, data=None, headers=None, tries=3):
        h = {"Authorization": f"Bearer {self.token}", "User-Agent": "ghp",
             "Accept": "application/vnd.github+json"}
        h.update(headers or {})
        last = None
        for i in range(tries):
            req = urllib.request.Request(url, method=method, data=data, headers=h)
            try:
                return OPENER.open(req, timeout=600)
            except urllib.error.HTTPError as e:
                if e.code >= 500 and i < tries - 1 and not hasattr(data, "read"):
                    time.sleep(2 * (i + 1)); continue
                raise
            except urllib.error.URLError as e:
                last = e
                if i < tries - 1 and not hasattr(data, "read"):
                    time.sleep(2 * (i + 1)); continue
                die(f"network error: {e.reason}")
        die(f"network error: {last}")

    def _fail(self, e):
        hint = ""
        if e.code == 403:
            hint = "  (token lacks permission: Contents, Workflows for .github/workflows, Actions for runs)"
        if e.code == 401:
            hint = "  (token rejected or expired)"
        die(f"GitHub said {e.code}: {e.read().decode(errors='replace')[:300]}{hint}")

    def call(self, method, path, body=None, ok404=False, raw=False, base=None):
        url = (base or f"{API}/repos/{self.repo}") + path
        hdr = {"Accept": "application/vnd.github.raw+json"} if raw else {}
        try:
            with self._open(method, url, json.dumps(body).encode() if body is not None else None, hdr) as r:
                data = r.read()
                return data if raw else json.loads(data or b"{}")
        except urllib.error.HTTPError as e:
            if ok404 and e.code == 404:
                return None
            self._fail(e)

    def download(self, url, dest, accept="application/octet-stream"):
        try:
            r = self._open("GET", url, headers={"Accept": accept})
        except urllib.error.HTTPError as e:
            self._fail(e)
        total, done, t0 = int(r.headers.get("Content-Length") or 0), 0, time.time()
        with r, open(dest, "wb") as f:
            while True:
                b = r.read(CHUNK)
                if not b:
                    break
                f.write(b); done += len(b)
                print(f"\r  {mb(done)}" + (f" / {mb(total)}" if total else ""), end="", flush=True)
        print(f"\r  {mb(done)} in {time.time() - t0:.0f}s, saved {dest}        ")

    def upload_stream(self, url, path):
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            try:
                with self._open("POST", url, f, {"Content-Type": "application/octet-stream",
                                                 "Content-Length": str(size)}, tries=1) as r:
                    return json.loads(r.read() or b"{}")
            except urllib.error.HTTPError as e:
                self._fail(e)

    def cpath(self, p):
        return "/contents/" + urllib.parse.quote(p.strip("/"))

    def meta(self, p):
        return self.call("GET", f"{self.cpath(p)}?ref={urllib.parse.quote(self.branch)}", ok404=True)

    def read(self, p):
        m = self.meta(p)
        if m is None:
            die(f"{p} not found on {self.branch}")
        if isinstance(m, list):
            die(f"{p} is a folder")
        if m.get("encoding") == "base64" and m.get("content"):
            return base64.b64decode(m["content"]), m["sha"]
        return self.call("GET", f"{self.cpath(p)}?ref={urllib.parse.quote(self.branch)}", raw=True), m["sha"]

    def write(self, p, data, msg):
        if len(data) > MAX_BYTES:
            die(f"{p}: {mb(len(data))} is over the repo limit (~100 MB). "
                f"Use:  python3 ghp.py release <tag> <file>   (up to 2 GB)")
        old = self.meta(p)
        body = {"message": msg, "branch": self.branch, "content": base64.b64encode(data).decode()}
        if isinstance(old, dict) and old.get("sha"):
            if old["sha"] == blob_sha(data):
                return None  # identical, nothing to commit
            body["sha"] = old["sha"]
        return self.call("PUT", self.cpath(p), body)["commit"]["html_url"]

    def tree(self):
        if not hasattr(self, "_tree"):
            t = self.call("GET", f"/git/trees/{urllib.parse.quote(self.branch)}?recursive=1", ok404=True)
            self._tree = (t or {}).get("tree", [])
            self._trunc = bool((t or {}).get("truncated"))
        return self._tree

    # releases
    def release(self, q, create=False):
        """Find a release by fuzzy tag. create=True: exact tag, or a new one if nothing fits."""
        rels = self.call("GET", "/releases?per_page=100")
        for r in rels:
            if r["tag_name"] == q:
                return r
        hits = rank(q, rels, lambda r: r["tag_name"])
        lab = lambda r: "(new release '%s')" % q if r is None else f"{r['tag_name']}  ({len(r.get('assets', []))} files)"
        if create:
            r = choose("release", q, hits + [None], lab) if hits else None
            if r is None:
                r = self.call("POST", "/releases", {"tag_name": q, "name": q, "target_commitish": self.branch})
                print(f"created release {q}")
            return r
        if not hits:
            die(f"no release matches '{q}'")
        return choose("release", q, hits, lab)


def blob_sha(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def client(a):
    c = load_conf()
    repo = a.repo or os.environ.get("GHP_REPO") or c.get("repo")
    token = os.environ.get("GITHUB_TOKEN") or c.get("token")
    saved = c.get("branch") if repo == c.get("repo") else None
    return Gh(repo, token, a.branch or saved)


def resolve_path(g, q, dirs=False, confirm=False):
    """Turn 'wf' into '.github/workflows/build-ipa.yml'. Exact path wins; falls back to
    what you typed if the repo listing is unavailable."""
    q = q.strip().strip("/")
    if not q and dirs:
        return ""
    t = g.tree()
    if not t:
        return q
    paths = [e["path"] for e in t if dirs or e["type"] == "blob"]
    if q in paths:
        return q
    base = lambda p: p.rsplit("/", 1)[-1]
    hits = rank(q, paths, base) or rank(q, paths, lambda p: p)
    if not hits:
        if g._trunc:
            return q
        die(f"no {'path' if dirs else 'file'} matches '{q}'")
    p = choose("file", q, sorted(hits, key=str.lower), lambda p: p)
    print("->", p)
    if confirm and input(f"really {confirm} {p}? [y/N] ").strip().lower() != "y":
        die("cancelled")
    return p


# ---------------------------------------------------------------- commands
def cmd_setup(a):
    c = load_conf()
    repo = input(f"Repo owner/name [{c.get('repo', '')}]: ").strip() or c.get("repo", "")
    token = input("Token (blank keeps the saved one): ").strip() or c.get("token", "")
    os.makedirs(os.path.dirname(CONF), exist_ok=True)
    g = Gh(repo, token)
    json.dump({"repo": repo, "token": token, "branch": g.branch}, open(CONF, "w"))
    try:
        os.chmod(CONF, 0o600)
    except OSError:
        pass
    print(f"OK: {repo}, default branch {g.branch}. Saved to {CONF}")
    print("When done: `python3 ghp.py forget` here, and delete the token on GitHub.")


def cmd_forget(a):
    c = load_conf(); c.pop("token", None)
    json.dump(c, open(CONF, "w"))
    print("Token removed from", CONF)


def cmd_ls(a):
    g = client(a)
    m = g.meta(resolve_path(g, a.path or "", dirs=True))
    if m is None:
        die("not found")
    if isinstance(m, dict):
        m = [m]
    for e in sorted(m, key=lambda e: (e["type"] != "dir", e["name"].lower())):
        print(f"{e['type'][:1]}  {e.get('size', 0):>10}  {e['path']}")


def cmd_cat(a):
    g = client(a)
    data, _ = g.read(resolve_path(g, a.path))
    sys.stdout.write(data.decode("utf-8", errors="replace"))


def cmd_get(a):
    g = client(a)
    a.path = resolve_path(g, a.path)
    data, _ = g.read(a.path)
    dest = a.local or os.path.basename(a.path)
    open(dest, "wb").write(data)
    print(f"Saved {dest} ({len(data)} bytes)")


def cmd_put(a):
    g = client(a)

    def one(full, target):
        url = g.write(target, open(full, "rb").read(), a.m or f"ghp: update {target}")
        print("unchanged" if url is None else "committed", target, "" if url is None else "-> " + url)

    if os.path.isdir(a.local):
        for root, dirs, files in os.walk(a.local):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for f in sorted(files):
                if f.startswith("."):
                    continue
                full = os.path.join(root, f)
                rel = os.path.relpath(full, a.local).replace(os.sep, "/")
                one(full, a.path.rstrip("/") + "/" + rel)
    else:
        one(a.local, a.path)


def cmd_edit(a):
    g = client(a)
    a.path = resolve_path(g, a.path)
    data, _ = g.read(a.path)
    text = data.decode("utf-8")
    n = len(re.findall(a.find, text, flags=re.M)) if a.regex else text.count(a.find)
    if n == 0:
        die("pattern not found. Nothing changed.")
    if n > 1 and not a.all:
        die(f"pattern matches {n} times. Be more specific, or add --all. Nothing changed.")
    new = re.sub(a.find, a.replace, text, flags=re.M) if a.regex else text.replace(a.find, a.replace)
    diff = list(difflib.unified_diff(text.splitlines(), new.splitlines(), "before", "after", lineterm="", n=1))
    print(f"{n} replacement(s). Diff (first 30 lines):")
    print("\n".join(diff[:30]))
    if a.dry:
        print("(dry run, nothing committed)")
        return
    print("committed ->", g.write(a.path, new.encode("utf-8"), a.m or f"ghp: edit {a.path}"))


def cmd_rm(a):
    g = client(a)
    a.path = resolve_path(g, a.path, confirm="delete")
    m = g.meta(a.path)
    if not isinstance(m, dict):
        die("file not found")
    g.call("DELETE", g.cpath(a.path),
           {"message": a.m or f"ghp: remove {a.path}", "sha": m["sha"], "branch": g.branch})
    print("deleted", a.path)


def cmd_mv(a):
    g = client(a)
    a.old = resolve_path(g, a.old)
    data, sha = g.read(a.old)
    g.write(a.new, data, f"ghp: move {a.old} -> {a.new}")
    g.call("DELETE", g.cpath(a.old), {"message": f"ghp: move {a.old} -> {a.new}", "sha": sha, "branch": g.branch})
    print("moved", a.old, "->", a.new)


def cmd_log(a):
    g = client(a)
    q = f"?sha={urllib.parse.quote(g.branch)}&per_page={a.n}"
    if a.path:
        q += "&path=" + urllib.parse.quote(resolve_path(g, a.path, dirs=True))
    for c in g.call("GET", "/commits" + q):
        msg = c["commit"]["message"].splitlines()[0][:70]
        print(c["sha"][:7], c["commit"]["author"]["date"][:10], msg)


def cmd_extract(a):
    z = zipfile.ZipFile(a.zipfile)
    hits = [n for n in z.namelist() if not n.endswith("/") and fnmatch.fnmatch(os.path.basename(n), a.glob)]
    if not hits:
        die(f"nothing in {a.zipfile} matches '{a.glob}'")
    out = a.out or "extracted"
    os.makedirs(out, exist_ok=True)
    g = client(a) if a.put else None
    seen = set()
    for n in sorted(hits):
        base = os.path.basename(n)
        if base in seen:
            print("skip duplicate name:", n); continue
        seen.add(base)
        data = z.read(n)
        open(os.path.join(out, base), "wb").write(data)
        print(f"{base}  {mb(len(data))}  sha256 {hashlib.sha256(data).hexdigest()[:16]}...")
        if g:
            target = a.put.rstrip("/") + "/" + base
            print("  committed ->", g.write(target, data, f"ghp: add {target}") or "unchanged")


# ---- big files: releases, split/join
def cmd_release(a):
    g = client(a)
    rel = g.release(a.tag, create=True)
    a.tag = rel["tag_name"]
    have = {x["name"]: x["id"] for x in rel.get("assets", [])}
    for path in a.files:
        if not os.path.isfile(path):
            die(f"{path} is not a file")
        name = os.path.basename(path)
        size = os.path.getsize(path)
        if size > 2 * 1024**3 - 1:
            die(f"{name}: {mb(size)} is over the 2 GB release-asset limit. Use `split` first.")
        if name in have:
            g.call("DELETE", f"/releases/assets/{have[name]}")
            print("replaced existing asset", name)
        print(f"uploading {name} ({mb(size)}) ... keep a-Shell open")
        up = f"{UPLOADS}/repos/{g.repo}/releases/{rel['id']}/assets?name={urllib.parse.quote(name)}"
        r = g.upload_stream(up, path)
        print("done:", r.get("browser_download_url", ""))


def cmd_releases(a):
    g = client(a)
    if a.tag:
        for x in g.release(a.tag).get("assets", []):
            print(f"{x['size']:>12}  {x['name']}")
    else:
        for r in g.call("GET", "/releases?per_page=30"):
            print(f"{r['tag_name']:<24} {len(r.get('assets', []))} asset(s)  {r['created_at'][:10]}")


def cmd_rget(a):
    g = client(a)
    rel = g.release(a.tag)
    x = pick("asset", a.name, rel.get("assets", []), lambda x: x["name"],
             label=lambda x: f"{x['name']}  ({mb(x['size'])})")
    g.download(f"{API}/repos/{g.repo}/releases/assets/{x['id']}", a.local or x["name"])


def cmd_rrm(a):
    g = client(a)
    rel = g.release(a.tag)
    if a.name:
        x = pick("asset", a.name, rel.get("assets", []), lambda x: x["name"])
        g.call("DELETE", f"/releases/assets/{x['id']}")
        print("deleted asset", x["name"]); return
    if input(f"delete the whole release {rel['tag_name']}? [y/N] ").strip().lower() != "y":
        die("cancelled")
    g.call("DELETE", f"/releases/{rel['id']}")
    print("deleted release", a.tag, "(the git tag stays; delete it on GitHub if you want)")


def cmd_split(a):
    size = a.mb * 1024 * 1024
    i = 0
    with open(a.file, "rb") as f:
        while True:
            block = f.read(CHUNK)
            if not block:
                break
            i += 1
            out = open(f"{a.file}.part{i:03d}", "wb")
            left = size
            while block:
                out.write(block); left -= len(block)
                if left <= 0:
                    break
                block = f.read(min(CHUNK, left))
            out.close()
    print(f"wrote {i} part(s) named {a.file}.partNNN. Rejoin with: python3 ghp.py join {a.file}")


def cmd_join(a):
    prefix = re.sub(r"\.part\d+$", "", a.prefix)
    parts = sorted(glob.glob(glob.escape(prefix) + ".part[0-9][0-9][0-9]*"))
    if not parts:
        die(f"no {prefix}.partNNN files here")
    out = a.out or prefix
    if os.path.exists(out):
        die(f"{out} already exists; pass a different output name")
    with open(out, "wb") as o:
        for p in parts:
            with open(p, "rb") as f:
                while True:
                    b = f.read(CHUNK)
                    if not b:
                        break
                    o.write(b)
    print(f"joined {len(parts)} part(s) -> {out} ({mb(os.path.getsize(out))})")


# ---- wire: add one step to a workflow without touching anything else
def _ind(l):
    return len(l) - len(l.lstrip(" "))


def _blank(l):
    return not l.strip()


def _comment(l):
    return l.lstrip().startswith("#")


def _content(l):
    return not _blank(l) and not _comment(l)


def _find_steps(lines):
    """-> [(job, steps_line, item_indent, [(start, end), ...])] for jobs with a block-style steps list."""
    for l in lines:
        if re.match(r"^\t| \t", l):
            die("the workflow uses tab indentation; I won't guess. Nothing changed.")
    st = next((i for i, l in enumerate(lines) if re.match(r"^jobs:\s*(#.*)?$", l.rstrip("\r\n"))), None)
    if st is None:
        die("no top-level 'jobs:' in this file. Nothing changed.")
    end = next((i for i in range(st + 1, len(lines)) if _content(lines[i]) and _ind(lines[i]) == 0), len(lines))
    ji = next((_ind(lines[i]) for i in range(st + 1, end) if _content(lines[i])), None)
    if ji is None:
        die("'jobs:' is empty. Nothing changed.")
    keys = [i for i in range(st + 1, end) if _content(lines[i]) and _ind(lines[i]) == ji
            and re.match(r"""^ *([\w.\-"']+):\s*(#.*)?$""", lines[i].rstrip("\r\n"))]
    out = []
    for n, k in enumerate(keys):
        jend = keys[n + 1] if n + 1 < len(keys) else end
        name = re.match(r""" *([\w.\-"']+):""", lines[k]).group(1).strip("\"'")
        ci = next((_ind(lines[i]) for i in range(k + 1, jend) if _content(lines[i])), None)
        sl = next((i for i in range(k + 1, jend) if _content(lines[i]) and _ind(lines[i]) == ci
                   and re.match(r"^ *steps:\s*(#.*)?$", lines[i].rstrip("\r\n"))), None)
        if sl is None:
            continue
        first = next((i for i in range(sl + 1, jend) if _content(lines[i])), None)
        if first is None or not lines[first].lstrip().startswith("-"):
            continue
        ii = _ind(lines[first])
        lend = jend
        for i in range(first, jend):
            if _content(lines[i]):
                d = _ind(lines[i])
                if d < ii or (d == ii and not lines[i].lstrip().startswith("-")):
                    lend = i
                    break
        starts = [i for i in range(first, lend) if _content(lines[i]) and _ind(lines[i]) == ii
                  and lines[i].lstrip().startswith("-")]
        items = [(a, starts[j + 1] if j + 1 < len(starts) else lend) for j, a in enumerate(starts)]
        out.append((name, sl, ii, items))
    if not out:
        die("found no job with a normal block-style 'steps:' list (flow style or reusable-workflow "
            "jobs are not edited). Nothing changed.")
    return out


def _insert_step(text, block_fn, marker, job_q, first):
    if marker in text:
        print("already wired (the marker is in the file). Nothing changed.")
        return None
    eol = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines(keepends=True)
    jobs = _find_steps(lines)
    job = pick("job", job_q, jobs, lambda j: j[0]) if job_q else choose(
        "job", "", jobs, lambda j: f"{j[0]}  ({len(j[3])} steps)")
    name, sl, ii, items = job
    pos = None
    if not first:
        for a, b in items:
            if re.search(r"uses:\s*actions/checkout@", "".join(lines[a:b])):
                e = b
                while e > a + 1 and (_blank(lines[e - 1]) or (_comment(lines[e - 1]) and _ind(lines[e - 1]) <= ii)):
                    e -= 1
                pos = e
                where = "right after the checkout step"
                break
    if pos is None:
        pos = items[0][0]
        while pos - 1 > sl and _comment(lines[pos - 1]):  # keep a comment attached to the step below it
            pos -= 1
        where = "as the first step"
    block = [x + eol for x in block_fn(ii)]
    new = lines[:pos] + block + lines[pos:]
    if pos == len(lines) and lines and not lines[-1].endswith(("\n", "\r")):
        block[-1] = block[-1].rstrip("\r\n")
        new = lines[:-1] + [lines[-1] + eol] + block
    # safety: removing exactly the inserted lines must give the original back
    if [x.rstrip("\r\n") for x in new[:pos] + new[pos + len(block):]] != [x.rstrip("\r\n") for x in lines]:
        die("internal check failed; refusing to change the file.")
    newtext = "".join(new)
    try:
        import yaml
        o, n = yaml.safe_load(text), yaml.safe_load(newtext)
        so, sn = o["jobs"][name]["steps"], n["jobs"][name]["steps"]
        k = next(i for i in range(len(sn)) if sn[:i] + sn[i + 1:] == so and i <= len(so))
        assert len(sn) == len(so) + 1 and {**o, "jobs": 0} == {**n, "jobs": 0}
    except ImportError:
        pass
    except Exception:
        die("the edited file did not parse as the original plus one step; refusing. Nothing changed.")
    print(f"job '{name}': adding the step {where}")
    return newtext


def _safe(*vals):
    for v in vals:
        if not re.match(r"^[\w.\-+@ /]+$", v):
            die(f"'{v}': only letters, digits and . _ - + @ / space are allowed in wired names")


def cmd_wire(a):
    kinds = ["release", "join"]
    kind = pick("wire kind", a.kind, kinds, lambda k: k)
    need = 3 if kind == "release" else 2
    if len(a.args) != need:
        die("usage:  wire release <workflow> <tag> <asset> [--to DIR]\n"
            "        wire join <workflow> <file>")
    g = client(a)
    paths = [p for p in (e["path"] for e in g.tree()) if p.startswith(".github/workflows/")
             and p.lower().endswith((".yml", ".yaml"))] if g.tree() else \
        [e["path"] for e in (g.meta(".github/workflows") or []) if e["name"].lower().endswith((".yml", ".yaml"))]
    wf = pick("workflow file", a.args[0], paths, lambda p: p.rsplit("/", 1)[-1], lambda p: p)
    if kind == "release":
        tag, asset = a.args[1], a.args[2]
        rels = g.call("GET", "/releases?per_page=100")
        rel = next((r for r in rels if r["tag_name"] == tag), None)
        hits = [] if rel else rank(tag, rels, lambda r: r["tag_name"])
        if hits:
            rel = choose("release", tag, hits, lambda r: r["tag_name"])
        if rel:
            tag = rel["tag_name"]
            names = [x["name"] for x in rel.get("assets", [])]
            ah = rank(asset, names, lambda n: n)
            if ah:
                asset = choose("asset", asset, ah, lambda n: n)
        else:
            print(f"(no release '{tag}' yet; wiring the names as typed)")
        _safe(tag, asset, a.to)
        marker = f"ghp-wire:release:{tag}:{asset}"
        mk = f'mkdir -p "{a.to}"' if a.to != "." else None
        dl = f'gh release download "{tag}" -p "{asset}" --repo "${{{{ github.repository }}}}" --clobber' + \
             (f' --dir "{a.to}"' if a.to != "." else "")

        def block(ii):
            sp = " " * ii
            L = [f'{sp}- name: "Fetch {asset} from release {tag}"  # {marker}', f"{sp}  run: |"]
            L += [f"{sp}    {x}" for x in ([mk] if mk else []) + [dl]]
            return L + [f"{sp}  env:", f"{sp}    GH_TOKEN: ${{{{ github.token }}}}"]
    else:
        pool = [e["path"] for e in g.tree() if re.search(r"\.part\d{3}$", e["path"])]
        names = sorted({re.sub(r"\.part\d{3}$", "", p) for p in pool})
        q = a.args[1].strip("/")
        bn = lambda p: p.rsplit("/", 1)[-1]
        if q in names:
            f = q
        elif rank(q, names, bn) or rank(q, names, lambda p: p):
            f = pick("split file", q, names, bn, lambda p: p)
        else:
            f = q
        if f not in names:
            print(f"(no {f}.partNNN files in the repo yet; wiring the name as typed)")
        _safe(f)
        marker = f"ghp-wire:join:{f}"

        def block(ii):
            sp = " " * ii
            return [f'{sp}- name: "Rejoin {f.rsplit("/", 1)[-1]} from its parts"  # {marker}',
                    f"{sp}  run: |", f'{sp}    cat "{f}".part* > "{f}"',
                    f'{sp}    ls -l "{f}"']

    data, _ = g.read(wf)
    old = data.decode("utf-8")
    new = _insert_step(old, block, marker, a.job, a.first)
    if new is None:
        return
    diff = list(difflib.unified_diff(old.splitlines(), new.splitlines(), wf + " (before)", wf + " (after)",
                                     lineterm="", n=2))
    print("\n".join(diff))
    if a.dry:
        print("(dry run, nothing committed)")
        return
    if not a.y:
        if not sys.stdin.isatty():
            die("not interactive: re-run with -y to commit, or --dry to preview")
        if input("commit this? [y/N] ").strip().lower() != "y":
            die("cancelled, nothing changed")
    print("committed ->", g.write(wf, new.encode("utf-8"), a.m or f"ghp: wire {kind} step into {wf.rsplit('/', 1)[-1]}"))


def cmd_share(a):
    """Upload logs/files to shared/ in the repo so Claude can read them without attachments.
    Files over 200 KB are gzipped (name gets .gz). Same name = overwritten. The repo is public,
    so everything shared is public: logs only, never tokens."""
    g = client(a)
    for path in a.files:
        if not os.path.isfile(path):
            die(f"{path} is not a file")
        data = open(path, "rb").read()
        name = os.path.basename(path)
        if len(data) > 200000:
            data = gzip.compress(data, 9)
            name += ".gz"
        target = "shared/" + name
        url = g.write(target, data, a.m or f"ghp: share {name}")
        print("unchanged" if url is None else "shared", target, f"({mb(len(data))})")
    print("Tell Claude: shared")


def cmd_runinfo(a):
    """One text file with everything about a workflow run: result, every step with its duration
    (slowest first), and the error lines with context. The full job log is saved next to it as .gz.
    Default: the latest run. Attach the .txt to the chat; nothing is made public."""
    g = client(a)
    rid = a.run_id
    if not rid:
        latest = g.call("GET", "/actions/runs?per_page=1")["workflow_runs"]
        if not latest:
            die("no runs yet")
        rid = latest[0]["id"]
    run = g.call("GET", f"/actions/runs/{rid}")
    when = lambda s: datetime.datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None
    out = [f"run {rid}: {run['name']} #{run.get('run_number')}  {run['status']}/{run['conclusion']}",
           f"commit {run['head_sha'][:10]} on {run['head_branch']}  {run['html_url']}",
           f"started {run['run_started_at']}  updated {run['updated_at']}", ""]
    gz = None
    for j in g.call("GET", f"/actions/runs/{rid}/jobs?per_page=100")["jobs"]:
        t0, t1 = when(j["started_at"]), when(j["completed_at"])
        out.append(f"JOB {j['name']}: {j['status']}/{j['conclusion']}" +
                   (f"  total {int((t1 - t0).total_seconds())}s" if t0 and t1 else ""))
        rows = []
        for st in j.get("steps", []):
            b, e = when(st.get("started_at")), when(st.get("completed_at"))
            rows.append((int((e - b).total_seconds()) if b and e else -1, st["number"], st["name"], st["conclusion"] or st["status"]))
        cnt = {}
        for r_ in rows:
            cnt[r_[3]] = cnt.get(r_[3], 0) + 1
        out.append("  step results: " + ", ".join(f"{k} {v}" for k, v in sorted(cnt.items())) +
                   f"   (skipped = gated by skip_checks: {cnt.get('skipped', 0)})")
        out.append("  steps by duration (slowest first):")
        for d, n, nm, c in sorted(rows, reverse=True):
            out.append(f"    {d:>5}s  #{n:<3} {c:<10} {nm}")
        out.append("  failed/cancelled steps:")
        bad = [r for r in rows if r[3] in ("failure", "cancelled", "timed_out")]
        out += [f"    #{n} {nm} ({c})" for d, n, nm, c in bad] or ["    none"]
        try:
            r = g._open("GET", f"{API}/repos/{g.repo}/actions/jobs/{j['id']}/logs", headers={"Accept": "application/vnd.github+json"})
            log = r.read()
            lines = log.decode("utf-8", "replace").splitlines()
            hit = [i for i, l in enumerate(lines) if "##[error]" in l or "::error" in l or "Error:" in l or "error:" in l]
            out.append(f"  log: {len(lines)} lines; error lines: {len(hit)} (first 40 with 2 lines of context):")
            shown = set()
            for i in hit[:40]:
                for k in range(max(0, i - 2), min(len(lines), i + 3)):
                    if k not in shown:
                        shown.add(k); out.append("    " + lines[k][:300])
                out.append("    ----")
            gz = gzip.compress(log, 9)
            open(f"runinfo-{rid}-{j['id']}-log.gz", "wb").write(gz)
        except urllib.error.HTTPError as e:
            out.append(f"  log not available: GitHub said {e.code} (token needs Actions: read)")
        out.append("")
    name = f"runinfo-{rid}.txt"
    open(name, "w").write("\n".join(out) + "\n")
    print(f"saved {name} ({len(out)} lines). Attach it to the chat (private).")


# ---- repomap: the whole repo in one txt
TEXT_SKIP = (".png", ".jpg", ".jpeg", ".gif", ".ico", ".zip", ".gz", ".7z", ".dll", ".exe", ".a", ".o",
             ".so", ".dylib", ".ipa", ".bin", ".img", ".ttf", ".otf", ".woff", ".woff2", ".pdf", ".mp3",
             ".wav", ".ogg", ".mp4", ".tar", ".xz", ".bz2", ".lib", ".pdb", ".car", ".nib")


def cmd_repomap(a):
    g = client(a)
    tree = g.tree()
    if not tree:
        die("could not read the repo tree")
    head = g.call("GET", f"/commits/{urllib.parse.quote(g.branch)}")
    files = [t for t in tree if t["type"] == "blob"]
    subs = [t for t in tree if t["type"] == "commit"]
    total = sum(t.get("size", 0) for t in files)
    out = [f"REPOMAP {g.repo}  branch {g.branch}  commit {head['sha'][:10]}  {head['commit']['message'].splitlines()[0][:80]}",
           f"{len(files)} files, {mb(total)}, {len(subs)} submodules" +
           ("   (GitHub truncated the tree: some files are missing)" if g._trunc else ""), ""]
    out.append("== SUBMODULES (not expanded here; use --repo owner/name to map one)")
    gm = g.call("GET", f"{g.cpath('.gitmodules')}?ref={urllib.parse.quote(g.branch)}", ok404=True)
    urls = {}
    if isinstance(gm, dict) and gm.get("content"):
        cur = None
        for l in base64.b64decode(gm["content"]).decode("utf-8", "replace").splitlines():
            l = l.strip()
            m = re.match(r'\[submodule "(.+)"\]', l)
            if m:
                cur = m.group(1)
            elif cur and l.startswith("url"):
                urls[cur] = l.split("=", 1)[1].strip()
    for t in subs:
        out.append(f"  {t['path']}  @{t['sha'][:10]}  {urls.get(t['path'], '')}")
    if not subs:
        out.append("  none")
    out += ["", "== FOLDERS (two levels: files, size)"]
    agg = {}
    for t in files:
        parts = t["path"].split("/")
        for d in range(1, min(len(parts), 3)):
            k = "/".join(parts[:d])
            n, b = agg.get(k, (0, 0))
            agg[k] = (n + 1, b + t.get("size", 0))
    for k in sorted(agg):
        out.append(f"  {'  ' * k.count('/')}{k.split('/')[-1]}/  {agg[k][0]} files, {mb(agg[k][1])}")
    out += ["", "== FILE TYPES"]
    ext = {}
    for t in files:
        e = os.path.splitext(t["path"])[1].lower() or "(none)"
        n, b = ext.get(e, (0, 0))
        ext[e] = (n + 1, b + t.get("size", 0))
    for e, (n, b) in sorted(ext.items(), key=lambda x: -x[1][1])[:30]:
        out.append(f"  {e:<10} {n:>6} files  {mb(b)}")
    out += ["", "== LARGEST FILES"]
    for t in sorted(files, key=lambda x: -x.get("size", 0))[:25]:
        out.append(f"  {mb(t.get('size', 0)):>10}  {t['path']}")
    out += ["", "== WORKFLOWS"]
    out += [f"  {t['path']}  {t.get('size', 0)} B" for t in files if t["path"].startswith(".github/workflows/")] or ["  none"]
    out += ["", "== FULL TREE (size in bytes, path)"]
    out += [f"  {t.get('size', 0):>9}  {t['path']}" for t in files]
    if a.glob:
        out += ["", f"== FILE CONTENTS matching {a.glob}  (text only, up to {a.kb} KB each)"]
        n = 0
        for t in files:
            p = t["path"]
            if not (fnmatch.fnmatch(p, a.glob) or fnmatch.fnmatch(os.path.basename(p), a.glob)):
                continue
            if p.lower().endswith(TEXT_SKIP) or t.get("size", 0) > a.kb * 1024:
                out.append(f"\n--- {p}  (skipped: binary or over {a.kb} KB)")
                continue
            raw = base64.b64decode(g.call("GET", f"/git/blobs/{t['sha']}")["content"])
            if b"\0" in raw:
                out.append(f"\n--- {p}  (skipped: binary)")
                continue
            out += [f"\n--- {p}", raw.decode("utf-8", "replace")]
            n += 1
        out.append(f"\n({n} files included)")
    text = "\n".join(out) + "\n"
    name = a.out or "repomap.txt"
    open(name, "w").write(text)
    print(f"saved {name}: {len(text.splitlines())} lines, {mb(len(text))}")
    if len(text) > 1_500_000:
        open(name + ".gz", "wb").write(gzip.compress(text.encode(), 9))
        print(f"also {name}.gz (smaller, attach this one)")


# ---- skipchecks: add a "skip the slow checks" tick-box to a workflow
SLOW_CHECKS = ["Check auto-tune", "Check the auto-tune log scanner's pair filter", "Check BCD's in-game layer",
               "Check online recommended settings", "Check built-in recommended game settings",
               "Check generated settings catalog", "Check Epic Games"]


def skipchecks_text(text, names, flag="skip_checks", all_checks=False):
    """Returns (new_text, notes). Pure function so it can be tested.
    all_checks: also gate every 'Check ...' step that has continue-on-error: true and no id:."""
    lines = text.split("\n")
    notes = []
    if not any(l.strip() == "workflow_dispatch:" for l in lines):
        die("this workflow has no 'workflow_dispatch:' line")
    has_input = any(re.match(rf"\s+{flag}:", l) for l in lines)
    if has_input:
        notes.append(f"input {flag} already exists; only steps are checked")
    out, i, extra, kept = [], 0, 0, []
    while i < len(lines):
        l = lines[i]
        out.append(l)
        if not has_input and l.strip() == "workflow_dispatch:":
            ind = l[:len(l) - len(l.lstrip())]
            nxt = next((x for x in lines[i + 1:] if x.strip() and not x.strip().startswith("#")), "")
            if nxt.strip().startswith("inputs:"):
                die("workflow_dispatch already has inputs: add the tick-box by hand")
            out += [f"{ind}  inputs:", f"{ind}    {flag}:",
                    f"{ind}      description: \"Skip the slow host checks (test builds)\"",
                    f"{ind}      type: boolean", f"{ind}      default: true"]
            has_input = True
        m = re.match(r"(\s*)- name:\s*(.+?)\s*$", l)
        if m:
            nm = m.group(2).strip("'\"")
            base = len(m.group(1))
            ind = m.group(1) + "  "
            j = i + 1
            block = []
            while j < len(lines) and (not lines[j].strip() or len(lines[j]) - len(lines[j].lstrip()) > base):
                block.append(lines[j]); j += 1
            listed = nm in names
            auto = (all_checks and nm.startswith("Check") and
                    any(re.match(rf"{ind}continue-on-error:\s*true\s*$", b) for b in block))
            if listed or auto:
                if any(re.match(rf"{ind}if:", b) for b in block):
                    notes.append(f"already has an 'if:': {nm}  (left alone)")
                elif auto and not listed and any(re.match(rf"{ind}id:", b) for b in block):
                    kept.append(nm)
                else:
                    out.append(f"{ind}if: ${{{{ !inputs.{flag} }}}}")
                    if listed:
                        notes.append(f"gated: {nm}")
                    else:
                        extra += 1
        i += 1
    if all_checks:
        notes.append(f"--all: gated {extra} more 'Check ...' steps (continue-on-error: true)")
        for k in kept:
            notes.append(f"kept (has an id: later steps may use): {k}")
    found = {n for n in names if any(re.match(r"\s*- name:\s*['\"]?" + re.escape(n) + r"['\"]?\s*$", l) for l in lines)}
    for n in names:
        if n not in found:
            notes.append(f"NOT FOUND: {n}")
    return "\n".join(out), notes


def cmd_skipchecks(a):
    g = client(a)
    wf = a.workflow or ".github/workflows/build-ipa.yml"
    data, _ = g.read(wf)
    new, notes = skipchecks_text(data.decode(), SLOW_CHECKS + list(a.extra or []), a.flag, a.all)
    for n in notes:
        print("  " + n)
    diff = list(difflib.unified_diff(data.decode().split("\n"), new.split("\n"), wf, wf + " (new)", lineterm="", n=1))
    if not diff:
        print("nothing to change"); return
    print("\n".join(diff[:80]))
    if a.dry:
        print("(--dry: nothing written)"); return
    if not a.y and input("commit this? [y/N] ").strip().lower() != "y":
        die("cancelled")
    url = g.write(wf, new.encode(), a.m or f"ci: {a.flag} tick-box for the slow host checks")
    print("committed " + (url or "(unchanged)"))
    print(f"Run it with the checks skipped (default) or untick '{a.flag}' on GitHub for a full build.")


# ---- stash / report: folders of files, and a one-shot report
def stash_files(files, folder):
    os.makedirs(folder, exist_ok=True)
    done = []
    for f in files:
        if not os.path.isfile(f):
            print(f"  skipped (not a file): {f}")
            continue
        dest = os.path.join(folder, os.path.basename(f))
        with open(f, "rb") as r, open(dest, "wb") as w:
            w.write(r.read())
        done.append(dest)
    return done


def cmd_stash(a):
    done = stash_files(a.files, a.folder)
    for d in done:
        print("  put " + d)
    if a.move:
        for f in a.files:
            if os.path.isfile(f) and os.path.abspath(f) != os.path.abspath(os.path.join(a.folder, os.path.basename(f))):
                os.remove(f)
        print("  (originals removed: --move)")
    if a.put and done:
        g = client(a)
        print("uploading to the repo (the repo is PUBLIC if it is public):")
        for d in done:
            url = g.write(d.replace(os.sep, "/"), open(d, "rb").read(), a.m or f"stash: {d}")
            print(f"  {d}  " + (url or "(unchanged)"))
    print(f"{len(done)} file(s) in {a.folder}/")


def workflow_report(text, flag="skip_checks"):
    """Count steps and say whether the skip tick-box covers them. Pure function."""
    lines = text.split("\n")
    rows = []
    for i, l in enumerate(lines):
        m = re.match(r"(\s*)- name:\s*(.+?)\s*$", l)
        if not m:
            continue
        base = len(m.group(1))
        j, block = i + 1, []
        while j < len(lines) and (not lines[j].strip() or len(lines[j]) - len(lines[j].lstrip()) > base):
            block.append(lines[j]); j += 1
        ind = m.group(1) + "  "
        rows.append({"name": m.group(2).strip("'\""),
                     "gated": any(f"inputs.{flag}" in b for b in block if re.match(rf"{ind}if:", b)),
                     "coe": any(re.match(rf"{ind}continue-on-error:\s*true\s*$", b) for b in block),
                     "id": any(re.match(rf"{ind}id:", b) for b in block),
                     "own_if": any(re.match(rf"{ind}if:", b) and f"inputs.{flag}" not in b for b in block)})
    chk = [r for r in rows if r["name"].startswith("Check")]
    gated = [r for r in rows if r["gated"]]
    left = [r for r in chk if r["coe"] and not r["gated"] and not r["id"] and not r["own_if"]]
    out = [f"WORKFLOW steps: {len(rows)}, 'Check ...' steps: {len(chk)}",
           f"has the {flag} input: {'yes' if any(re.match(rf'\s+{flag}:', l) for l in lines) else 'NO'}",
           f"gated by {flag}: {len(gated)}",
           f"--all would still add: {len(left)} (Check steps with continue-on-error, no id, no own if)"]
    if not gated:
        out.append("verdict: nothing is gated")
    elif not left:
        out.append(f"verdict: every eligible Check step is gated ({len(gated)} gated) - --all is applied")
    else:
        out.append(f"verdict: {len(gated)} gated, {len(left)} eligible Check steps still run - run: python3 ghp.py skipchecks --all")
    if left and len(left) <= 40:
        out += ["  not gated: " + r["name"] for r in left]
    return "\n".join(out) + "\n"


def cmd_report(a):
    g = client(a)
    folder = a.dir or time.strftime("reports/%Y-%m-%d-%H%M")
    os.makedirs(folder, exist_ok=True)
    here = os.getcwd()
    import argparse as _ap
    made = []
    try:
        os.chdir(folder)
        ns = _ap.Namespace(**vars(a))
        ns.run_id = a.run_id
        cmd_runinfo(ns)
        made += [f for f in glob.glob("runinfo-*") if f not in made]
        wf, _ = g.read(".github/workflows/build-ipa.yml")
        open("workflow-skip-report.txt", "w").write(workflow_report(wf.decode()))
        made.append("workflow-skip-report.txt")
        print(open("workflow-skip-report.txt").read())
        if not a.no_repomap:
            ns2 = _ap.Namespace(**vars(a))
            ns2.glob, ns2.kb, ns2.out = None, 60, "repomap.txt"
            cmd_repomap(ns2)
            made += ["repomap.txt"] + (["repomap.txt.gz"] if os.path.exists("repomap.txt.gz") else [])
    finally:
        os.chdir(here)
    print(f"\nfolder: {folder}/")
    for f in sorted(os.listdir(folder)):
        print(f"  {f}  {os.path.getsize(os.path.join(folder, f)) // 1024} KB")
    if a.put:
        print("uploading to the repo (PUBLIC if the repo is public):")
        for f in sorted(os.listdir(folder)):
            p = f"{folder}/{f}"
            print("  " + p + "  " + (g.write(p, open(p, "rb").read(), f"report: {p}") or "(unchanged)"))
    print("Attach runinfo-*.txt and workflow-skip-report.txt (small, private). Repomap is big; attach only if I ask.")


# ---- actions
def cmd_run(a):
    g = client(a)
    wfs = [w for w in g.call("GET", "/actions/workflows?per_page=100")["workflows"] if w.get("state") == "active"]
    f = lambda w: os.path.basename(w["path"])
    wf = pick("workflow", a.workflow, wfs, f, lambda w: w["name"], label=lambda w: f"{f(w)}  ({w['name']})")
    ref = a.ref or g.branch
    runs_url = f"/actions/workflows/{wf['id']}/runs?event=workflow_dispatch&per_page=1"
    prev = (g.call("GET", runs_url)["workflow_runs"] or [{"id": 0}])[0]["id"]
    g.call("POST", f"/actions/workflows/{wf['id']}/dispatches", {"ref": ref})
    print(f"started {f(wf)} on {ref}" + ("" if a.w else "   (add -w to watch it)"))
    if not a.w:
        return
    run = None
    for _ in range(15):
        time.sleep(2)
        r = (g.call("GET", runs_url)["workflow_runs"] or [{"id": 0}])[0]
        if r["id"] > prev:
            run = r; break
    if not run:
        die("started, but the new run did not show up yet. Check: python3 ghp.py runs")
    t0, last = time.time(), None
    try:
        while True:
            run = g.call("GET", f"/actions/runs/{run['id']}")
            state = run["status"] if run["status"] != "completed" else run["conclusion"]
            print(f"\r  {state:<14} {int(time.time() - t0)}s   ", end="", flush=True)
            if run["status"] == "completed":
                break
            time.sleep(5)
    except KeyboardInterrupt:
        print("\nstopped watching (the run keeps going)")
    print(f"\n{run['html_url']}")


def cmd_runs(a):
    g = client(a)
    for r in g.call("GET", f"/actions/runs?per_page={a.n}")["workflow_runs"]:
        print(r["id"], f"{r['status']}/{r['conclusion'] or '-'}", r["name"], r["head_branch"], r["html_url"])


def cmd_artifacts(a):
    g = client(a)
    rid = a.run_id
    if not rid:
        latest = g.call("GET", "/actions/runs?per_page=1")["workflow_runs"]
        if not latest:
            die("no runs yet")
        rid = latest[0]["id"]
        print(f"latest run {rid}")
    arts = g.call("GET", f"/actions/runs/{rid}/artifacts")["artifacts"]
    if a.get is None:
        for x in arts:
            print(f"{x['size_in_bytes']:>12}  {x['name']}" + ("  (expired)" if x["expired"] else ""))
        return
    live = [x for x in arts if not x["expired"]]
    x = pick("artifact", a.get, live, lambda x: x["name"],
             label=lambda x: f"{x['name']}  ({mb(x['size_in_bytes'])})")
    g.download(f"{API}/repos/{g.repo}/actions/artifacts/{x['id']}/zip", x["name"] + ".zip")


def _run_id(s):
    m = re.search(r"/runs/(\d+)", s or "")
    return m.group(1) if m else (s or "")


def cmd_steplog(a):
    """Print ONE step's log (picked by name) from a run. steplog <run-id|url> <step words> [-n 80] [--grep TXT]"""
    g = client(a)
    rid = _run_id(a.run_id)
    jobs = g.call("GET", f"/actions/runs/{rid}/jobs?per_page=100")["jobs"]
    q = a.step.lower().split()
    hits = [(j, s) for j in jobs for s in j.get("steps", []) if all(w in s["name"].lower() for w in q)]
    if not hits:
        die(f"no step matches '{a.step}'")
    if len(hits) > 1:
        for i, (j, s) in enumerate(hits[:9], 1):
            print(f"  {i}  #{s['number']} {s['name'][:90]}")
        k = input("which? [1] ").strip() or "1"
        hits = [hits[int(k) - 1]]
    j, s = hits[0]
    r = g._open("GET", f"{API}/repos/{g.repo}/actions/jobs/{j['id']}/logs", headers={"Accept": "application/vnd.github+json"})
    lines = r.read().decode("utf-8", "replace").splitlines()
    b, e = (s.get("started_at") or "")[:19], (s.get("completed_at") or "9")[:19]
    sel = [l for l in lines if b <= l[:19] <= e]
    if a.grep:
        sel = [l for l in sel if a.grep.lower() in l.lower()]
    name = f"steplog-{rid}-{s['number']}.txt"
    open(name, "w").write("\n".join(sel) + "\n")
    print(f"step #{s['number']} {s['name']}: {s['conclusion']}, {len(sel)} lines -> {name}")
    print("\n".join(l[28:300] for l in sel[-a.n:]))


def cmd_grep(a):
    """Search the WHOLE repo (default branch) for text. grep <pattern> [--glob '*.c'] [-C 2] [-i] [--regex] [--max 200]
    Reads each text file once (blobs, 8 at a time), prints path:line:text, saves everything to grep-<pattern>.txt."""
    from concurrent.futures import ThreadPoolExecutor
    g = client(a)
    flags = re.I if a.i else 0
    rx = re.compile(a.pattern if a.regex else re.escape(a.pattern), flags)
    globs = a.glob.split(",") if a.glob else []
    skip_ext = (".png", ".jpg", ".jpeg", ".gif", ".zip", ".gz", ".7z", ".dll", ".exe", ".dylib", ".a", ".o", ".ipa", ".bin", ".ttf", ".ico", ".pdf", ".mp3", ".ogg", ".wav", ".img", ".tar")
    files = [e for e in g.tree() if e["type"] == "blob" and e.get("size", 0) <= a.kb * 1024
             and not e["path"].lower().endswith(skip_ext)
             and (not globs or any(fnmatch.fnmatch(e["path"], x) or fnmatch.fnmatch(os.path.basename(e["path"]), x) for x in globs))]
    if g._trunc:
        print("warning: repo tree is truncated by GitHub; some files are not searched")
    print(f"searching {len(files)} files for {a.pattern!r} ...")

    def one(e):
        try:
            j = g.call("GET", f"/git/blobs/{e['sha']}")
            raw = base64.b64decode(j["content"])
        except SystemExit:
            return e["path"], None
        except Exception:
            return e["path"], None
        if b"\0" in raw[:4096]:
            return e["path"], None
        return e["path"], raw.decode("utf-8", "replace").splitlines()

    out, shown, nfiles = [], 0, 0
    with ThreadPoolExecutor(8) as ex:
        for path, lines in ex.map(one, files):
            if not lines:
                continue
            hit = [i for i, l in enumerate(lines) if rx.search(l)]
            if not hit:
                continue
            nfiles += 1
            marks = set()
            for i in hit:
                marks.update(range(max(0, i - a.C), min(len(lines), i + a.C + 1)))
            last = -2
            for i in sorted(marks):
                if i != last + 1 and last >= 0:
                    out.append("--")
                out.append(f"{path}:{i + 1}{':' if i in hit else '-'} {lines[i][:240]}")
                last = i
            shown += len(hit)
    name = "grep-" + re.sub(r"[^A-Za-z0-9]+", "_", a.pattern)[:30] + ".txt"
    open(name, "w").write("\n".join(out) + "\n")
    print("\n".join(out[:a.max]))
    if len(out) > a.max:
        print(f"... {len(out) - a.max} more lines, all in {name}")
    print(f"{shown} match(es) in {nfiles} file(s) -> {name}")


def cmd_show(a):
    """Print a line range of a repo file: show <path> <from> [to]   (numbered, so you can quote lines)"""
    g = client(a)
    data, _ = g.read(resolve_path(g, a.path))
    lines = data.decode("utf-8", "replace").splitlines()
    lo, hi = max(1, a.start), min(len(lines), a.end or a.start + 60)
    for i in range(lo, hi + 1):
        print(f"{i:>6}  {lines[i - 1]}")


def cmd_apply(a):
    """Run a patcher on a repo file and commit the result: apply <patcher.py> <repo-path> [-m MSG] [-y]
    Fetches the file, runs `python3 patcher.py wf.yml` in a temp folder, shows the diff, asks, then commits the new file."""
    import subprocess, tempfile, difflib
    g = client(a)
    path = resolve_path(g, a.path)
    data, _ = g.read(path)
    d = tempfile.mkdtemp()
    base = os.path.join(d, os.path.basename(path))
    open(base, "wb").write(data)
    pat = os.path.abspath(a.patcher)
    before = set(os.listdir(d))
    r = subprocess.run([sys.executable, pat, os.path.basename(path)], cwd=d, capture_output=True, text=True)
    print((r.stdout + r.stderr)[-3000:])
    new = [f for f in os.listdir(d) if f not in before]
    out = os.path.join(d, new[0]) if new else (base if open(base, "rb").read() != data else None)
    if r.returncode or not out:
        die("patcher made no new file (or failed); nothing committed")
    res = open(out, "rb").read()
    if res == data:
        die("no change; nothing committed")
    if not a.y and input("commit this to " + path + "? [y/N] ").strip().lower() != "y":
        die("cancelled")
    url = g.write(path, res, a.m or f"ghp: apply {os.path.basename(pat)} to {path}")
    print("committed", path, "-> " + str(url))


def main():
    p = argparse.ArgumentParser(prog="ghp.py", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--repo")
    p.add_argument("--branch")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, *args):
        sp = sub.add_parser(name)
        for x in args:
            sp.add_argument(x)
        sp.add_argument("--repo", default=argparse.SUPPRESS)
        sp.add_argument("--branch", default=argparse.SUPPRESS)
        sp.set_defaults(fn=fn)
        return sp

    add("setup", cmd_setup)
    add("forget", cmd_forget)
    add("ls", cmd_ls).add_argument("path", nargs="?", default="")
    add("cat", cmd_cat, "path")
    add("get", cmd_get, "path").add_argument("local", nargs="?")
    add("put", cmd_put, "local", "path").add_argument("-m")
    sp = add("edit", cmd_edit, "path")
    sp.add_argument("--find", required=True)
    sp.add_argument("--replace", required=True)
    sp.add_argument("--regex", action="store_true")
    sp.add_argument("--all", action="store_true")
    sp.add_argument("--dry", action="store_true")
    sp.add_argument("-m")
    add("rm", cmd_rm, "path").add_argument("-m")
    add("mv", cmd_mv, "old", "new")
    sp = add("log", cmd_log)
    sp.add_argument("path", nargs="?", default="")
    sp.add_argument("-n", type=int, default=10)
    sp = add("extract", cmd_extract, "zipfile", "glob")
    sp.add_argument("--out")
    sp.add_argument("--put")
    sp = add("release", cmd_release, "tag")
    sp.add_argument("files", nargs="+")
    add("releases", cmd_releases).add_argument("tag", nargs="?")
    sp = add("rget", cmd_rget, "tag")
    sp.add_argument("name", nargs="?", default="")
    sp.add_argument("local", nargs="?")
    add("rrm", cmd_rrm, "tag").add_argument("name", nargs="?")
    sp = add("split", cmd_split, "file")
    sp.add_argument("--mb", type=int, default=90)
    add("join", cmd_join, "prefix").add_argument("out", nargs="?")
    sp = add("wire", cmd_wire, "kind")
    sp.add_argument("args", nargs="*")
    sp.add_argument("--job")
    sp.add_argument("--to", default=".")
    sp.add_argument("--first", action="store_true")
    sp.add_argument("--dry", action="store_true")
    sp.add_argument("-y", action="store_true")
    sp.add_argument("-m")
    add("runinfo", cmd_runinfo).add_argument("run_id", nargs="?")
    sp = add("repomap", cmd_repomap)
    sp.add_argument("--glob")
    sp.add_argument("--kb", type=int, default=60)
    sp.add_argument("--out")
    sp = add("skipchecks", cmd_skipchecks)
    sp.add_argument("workflow", nargs="?", default="")
    sp.add_argument("--flag", default="skip_checks")
    sp.add_argument("--extra", action="append")
    sp.add_argument("--all", action="store_true")
    sp.add_argument("--dry", action="store_true")
    sp.add_argument("-y", action="store_true")
    sp.add_argument("-m")
    sp = add("stash", cmd_stash, "folder")
    sp.add_argument("files", nargs="+")
    sp.add_argument("--put", action="store_true")
    sp.add_argument("--move", action="store_true")
    sp.add_argument("-m")
    sp = add("steplog", cmd_steplog, "run_id")
    sp.add_argument("step")
    sp.add_argument("-n", type=int, default=60)
    sp.add_argument("--grep")
    sp = add("grep", cmd_grep, "pattern")
    sp.add_argument("--glob")
    sp.add_argument("-C", type=int, default=0)
    sp.add_argument("-i", action="store_true")
    sp.add_argument("--regex", action="store_true")
    sp.add_argument("--max", type=int, default=120)
    sp.add_argument("--kb", type=int, default=600)
    sp = add("show", cmd_show, "path")
    sp.add_argument("start", type=int)
    sp.add_argument("end", type=int, nargs="?")
    sp = add("apply", cmd_apply, "patcher")
    sp.add_argument("path")
    sp.add_argument("-y", action="store_true")
    sp.add_argument("-m")
    sp = add("report", cmd_report)
    sp.add_argument("run_id", nargs="?")
    sp.add_argument("--dir")
    sp.add_argument("--put", action="store_true")
    sp.add_argument("--no-repomap", action="store_true")
    sp = add("share", cmd_share)
    sp.add_argument("files", nargs="+")
    sp.add_argument("-m")
    sp = add("run", cmd_run)
    sp.add_argument("workflow", nargs="?", default="")
    sp.add_argument("--ref")
    sp.add_argument("-w", action="store_true")
    add("runs", cmd_runs).add_argument("-n", type=int, default=5)
    sp = add("artifacts", cmd_artifacts)
    sp.add_argument("run_id", nargs="?")
    sp.add_argument("--get", nargs="?", const="", default=None)

    a = p.parse_args(expand_command(sys.argv[1:]))
    for k in ("repo", "branch"):
        if not hasattr(a, k):
            setattr(a, k, None)
    a.fn(a)


if __name__ == "__main__":
    main()