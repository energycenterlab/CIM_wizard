"""Scenario for the cim_wizard_2 data-flow video (and arch plan §25.7).

A study area that crosses three DSM coverage zones, as in the user's sketch of 2026-12-02:
no DSM, DSM 50 cm (a large rectangle), DSM 10 cm (a rotated tile). Inside it: 10,000 buildings,
20,000 trees, about 9,800 street lamps (scaled from the 51,090 city-wide estimate) and relief.
Coverage and counts are an illustration; the pool budget comes from eclab3 as measured on
2026-12-02 (32 vCPU, 125 GB RAM, 114 GB available, load 1.2).

The script builds a procedural city, cuts it into fixed L2 chunks (~500 buildings, whole blocks,
Hilbert order), derives each chunk's effective method chain from coverage, makes the job DAG with
grouping, cache hits and one shared job set, and list-schedules it on the pool (slots, MB, I/O
lanes, one transient 503 with a breaker pause). Output: scenario.json for page.html.

    python scenario.py
"""
import json
import random
from pathlib import Path

HERE = Path(__file__).parent
rng = random.Random(7)

# ---------------------------------------------------------------- the sketch (photo pixel units)
NO_DSM = (135, 40, 1340, 855)
DSM50 = (325, 100, 1135, 690)
DSM10 = [(912, 262), (1058, 375), (880, 525), (745, 400)]
STUDY = (875, 398, 1245, 570)

SERVER = {"host": "eclab3 · 130.192.238.11", "cores": 32, "ram_gb": 125, "ram_free_gb": 114, "load": 1.2,
          "slots": 28, "pool_gb": 90, "lanes": {"citydb": 4, "datalake": 6}}


def in_poly(x, y, poly):
    inside, n = False, len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def in_rect(x, y, r):
    return r[0] <= x <= r[2] and r[1] <= y <= r[3]


def zone(x, y):
    if in_poly(x, y, DSM10):
        return 10
    if in_rect(x, y, DSM50):
        return 50
    return 0


# ---------------------------------------------------------------- streets and blocks
x0, y0, x1, y1 = STUDY
xs, ys = [x0], [y0]
while xs[-1] < x1 - 8:
    xs.append(min(x1, xs[-1] + rng.uniform(15, 22)))
xs[-1] = x1
while ys[-1] < y1 - 8:
    ys.append(min(y1, ys[-1] + rng.uniform(12, 17)))
ys[-1] = y1
ST = 1.6  # half street width
blocks = []
for i in range(len(xs) - 1):
    for j in range(len(ys) - 1):
        blocks.append({"x0": xs[i] + ST, "y0": ys[j] + ST, "x1": xs[i + 1] - ST, "y1": ys[j + 1] - ST})
parks = set(rng.sample(range(len(blocks)), 4))

# ---------------------------------------------------------------- buildings (perimeter blocks, Torino style)
cands = []
for bi, b in enumerate(blocks):
    if bi in parks:
        continue
    cx = b["x0"] + 0.4
    while cx < b["x1"] - 1.4:
        cy = b["y0"] + 0.4
        while cy < b["y1"] - 1.4:
            inner = (b["x0"] + 4.2 < cx < b["x1"] - 5.6) and (b["y0"] + 4.2 < cy < b["y1"] - 5.6)
            if not inner or rng.random() < 0.7:
                cands.append((bi, cx, cy))
            cy += rng.uniform(1.7, 1.88)
        cx += rng.uniform(1.8, 2.0)
picked = rng.sample(cands, 10000) if len(cands) >= 10000 else cands
buildings = []
for bi, cx, cy in picked:
    w, h = rng.uniform(1.2, 1.6), rng.uniform(1.15, 1.55)
    buildings.append({"b": bi, "x": cx, "y": cy, "w": w, "h": h})

# ---------------------------------------------------------------- trees and lamps along streets, trees in parks
def curb_points(spacing, offset, jitter):
    pts = []
    for x in xs:
        y = y0
        while y < y1:
            for s in (-1, 1):
                pts.append((x + s * offset + rng.uniform(-jitter, jitter), y))
            y += spacing * rng.uniform(0.8, 1.2)
    for yv in ys:
        x = x0
        while x < x1:
            for s in (-1, 1):
                pts.append((x, yv + s * offset + rng.uniform(-jitter, jitter)))
            x += spacing * rng.uniform(0.8, 1.2)
    return [p for p in pts if in_rect(p[0], p[1], STUDY)]


tree_c = curb_points(0.85, 1.1, 0.15)
for bi in parks:
    b = blocks[bi]
    for _ in range(1400):
        tree_c.append((rng.uniform(b["x0"], b["x1"]), rng.uniform(b["y0"], b["y1"])))
trees = rng.sample(tree_c, 20000)
lamp_c = curb_points(1.62, 0.75, 0.0)
lamps = rng.sample(lamp_c, min(9800, len(lamp_c)))

# ---------------------------------------------------------------- fixed L2 chunks: whole blocks in Hilbert order
def hilbert(n, x, y):
    d, s = 0, n // 2
    while s > 0:
        rx = 1 if x & s else 0
        ry = 1 if y & s else 0
        d += s * s * ((3 * rx) ^ ry)
        if ry == 0:
            if rx == 1:
                x, y = s - 1 - x, s - 1 - y
            x, y = y, x
        s //= 2
    return d


nb_block = [0] * len(blocks)
for bd in buildings:
    nb_block[bd["b"]] += 1
order = sorted(range(len(blocks)), key=lambda i: hilbert(
    64, int(((blocks[i]["x0"] + blocks[i]["x1"]) / 2 - x0) / (x1 - x0) * 63),
    int(((blocks[i]["y0"] + blocks[i]["y1"]) / 2 - y0) / (y1 - y0) * 63)))
block_chunk, cid, acc = {}, 0, 0
for bi in order:
    if acc >= len(buildings) / 20 and cid < 19:
        cid, acc = cid + 1, 0
    block_chunk[bi] = cid
    acc += nb_block[bi]
N_CHUNK = cid + 1


def chunk_of(x, y):
    for bi, b in enumerate(blocks):
        if b["x0"] - ST <= x <= b["x1"] + ST and b["y0"] - ST <= y <= b["y1"] + ST:
            return block_chunk[bi]
    return 0


# ---------------------------------------------------------------- final method per object
muni_missing = set(rng.sample(range(len(buildings)), 1100))
for i, bd in enumerate(buildings):
    bd["c"] = block_chunk[bd["b"]]
    z = zone(bd["x"], bd["y"])
    bd["z"] = z
    fail = rng.random() < 0.03
    if z == 10 and not fail:
        m = "dsm10"
    elif z in (10, 50) and not (fail and z == 50):
        m = "dsm50"
    elif i not in muni_missing:
        m = "municipal"
    else:
        m = "const12"
    bd["m"] = m
tree_rows = []
for (x, y) in trees:
    z = zone(x, y)
    tree_rows.append([round(x, 1), round(y, 1), chunk_of(x, y), "dsm" if z else "census"])
lamp_rows = []
for (x, y) in lamps:
    z = zone(x, y)
    lamp_rows.append([round(x, 1), round(y, 1), chunk_of(x, y), "dsm10" if z == 10 else "class"])

# ---------------------------------------------------------------- chunks: coverage, chains
chunks = []
for c in range(N_CHUNK):
    bl = [bd for bd in buildings if bd["c"] == c]
    n = len(bl)
    f10 = sum(1 for bd in bl if bd["z"] == 10) / max(n, 1)
    f50 = sum(1 for bd in bl if bd["z"] in (10, 50)) / max(n, 1)
    chain = (["dsm10"] if f10 > 0 else []) + (["dsm50"] if f50 > 0 else []) + ["municipal", "const12"]
    cx = sum(bd["x"] for bd in bl) / n
    cy = sum(bd["y"] for bd in bl) / n
    chunks.append({"id": c, "n": n, "trees": sum(1 for t in tree_rows if t[2] == c),
                   "lamps": sum(1 for l in lamp_rows if l[2] == c), "f10": round(f10, 3), "f50": round(f50, 3),
                   "chain": chain, "cx": round(cx, 1), "cy": round(cy, 1)})

# ---------------------------------------------------------------- jobs
WEST_CACHED = {c["id"] for c in chunks if c["cx"] < 955}          # a batch of last week covered these
SHARED = set(sorted([c["id"] for c in chunks if c["f50"] > 0.5], key=lambda i: chunks[i]["cx"])[-3:])
jobs = []


def job(c, pipe, name, kind, dur, threads=1, mb=300, lane=None, deps=(), steps=1, status="new"):
    j = {"id": len(jobs), "c": c, "pipe": pipe, "name": name, "kind": kind, "dur": round(dur, 2),
         "threads": threads, "mb": mb, "lane": lane, "deps": list(deps), "steps": steps, "status": status}
    jobs.append(j)
    return j["id"]


for ch in chunks:
    c, n, f10, f50 = ch["id"], ch["n"], ch["f10"], ch["f50"]
    west = c in WEST_CACHED
    cached = "cached" if west else "new"
    rb = job(c, "io", "read buildings", "io", 4 + n / 100, mb=300, lane="citydb", status=cached)
    rt = job(c, "io", "read trees", "io", 3 + ch["trees"] / 250, mb=250, lane="citydb")
    rl = job(c, "io", "read lamps", "io", 2 + ch["lamps"] / 300, mb=150, lane="citydb")
    rm = job(c, "io", "read municipal data", "io", 4.0, mb=150, lane="datalake")
    rdtm = job(c, "io", "read DTM window", "io", 6.0, mb=300, lane="datalake", status=cached)
    rd10 = job(c, "io", "read DSM 10 cm window", "io", 10 + 40 * f10, mb=1500, lane="datalake", status=cached) if f10 else None
    rd50 = job(c, "io", "read DSM 50 cm window", "io", 8.0, mb=500, lane="datalake", status=cached) if f50 else None
    if not f50:  # no DSM at all: footprint and the whole cheap chain in one job
        hb = job(c, "buildings", "footprint → municipal → 12 m → storeys → volume", "group", 5.0, mb=500,
                 deps=[rb, rm], steps=5)
        roof = None
    else:
        fp = job(c, "buildings", "footprint", "cpu", 2.0, mb=300, deps=[rb], status=cached)
        prev = fp
        if rd10 is not None:
            prev = job(c, "buildings", "height · DSM 10 cm", "heavy", 15 + 110 * f10, threads=4, mb=3600,
                       deps=[fp, rd10, rdtm], status=cached)
        prev = job(c, "buildings", "height · DSM 50 cm", "cpu", 8 + 30 * f50, threads=1, mb=900,
                   deps=[prev, rd50, rdtm], status=cached)
        hb = job(c, "buildings", "municipal → 12 m → storeys → volume", "group", 4.0, mb=400, deps=[prev, rm], steps=4)
        roof = job(c, "buildings", "roof slope, aspect, type", "heavy", 12 + 50 * f50, threads=2, mb=1800,
                   deps=[fp, rd10 if rd10 is not None else rd50, rdtm], status="shared" if c in SHARED else "new")
    job(c, "io", "write buildings", "write", 8.0, mb=200, lane="citydb", deps=[hb] + ([roof] if roof is not None else []))
    if f50:
        th = job(c, "trees", "tree height · canopy from DSM", "heavy", 10 + 35 * f50, threads=2, mb=1200,
                 deps=[rt, rd10 if rd10 is not None else rd50, rdtm])
        tt = job(c, "trees", "census class → crown → species", "group", 3.0, mb=300, deps=[th, rm], steps=3)
    else:
        tt = job(c, "trees", "census height → crown → species", "group", 3.5, mb=300, deps=[rt, rm], steps=3)
    job(c, "io", "write trees", "write", 7.0, mb=200, lane="citydb", deps=[tt])
    if rd10 is not None:
        lh = job(c, "lamps", "lamp height · DSM 10 cm", "cpu", 5 + 20 * f10, mb=700, deps=[rl, rd10, rdtm])
        lt = job(c, "lamps", "lamp class default (estimate)", "cpu", 1.0, mb=200, deps=[lh])
    else:
        lt = job(c, "lamps", "lamp class default (estimate)", "cpu", 1.0, mb=200, deps=[rl])
    job(c, "io", "write lamps", "write", 5.0, mb=200, lane="citydb", deps=[lt])
    rg = job(c, "relief", "relief grid from DTM", "cpu", 25.0, threads=2, mb=1500, deps=[rdtm])
    job(c, "relief", "relief → CityJSON (import later)", "cpu", 4.0, mb=300, deps=[rg])

# ---------------------------------------------------------------- list scheduling on the pool
def simulate(jobs, use_cache=True, fail_job=None):
    S = SERVER
    st = {j["id"]: {"start": None, "end": None, "slots": [], "attempts": 1} for j in jobs}
    done = set()
    for j in jobs:
        if use_cache and j["status"] == "cached":
            st[j["id"]].update(start=0.0, end=0.0)
            done.add(j["id"])
    rank = {}

    def cp(jid):  # critical path length (priority)
        if jid in rank:
            return rank[jid]
        succ = [k for k in jobs if jid in k["deps"]]
        rank[jid] = jobs[jid]["dur"] + max((cp(k["id"]) for k in succ), default=0)
        return rank[jid]

    for j in jobs:
        cp(j["id"])
    t, running, free = 0.0, {}, list(range(S["slots"]))
    lanes = {k: 0 for k in S["lanes"]}
    mb_used, peak_mb, breaker_until = 0, 0, -1
    failed_once = False
    events = []
    while len(done) < len(jobs):
        ready = [j for j in jobs if j["id"] not in done and j["id"] not in running and st[j["id"]]["start"] is None
                 and all(d in done for d in j["deps"])]
        ready.sort(key=lambda j: (-rank[j["id"]], j["id"]))
        for j in ready:
            if j["threads"] > len(free) or mb_used + j["mb"] > S["pool_gb"] * 1000:
                continue
            if j["lane"]:
                if lanes[j["lane"]] >= S["lanes"][j["lane"]]:
                    continue
                if j["lane"] == "datalake" and t < breaker_until:
                    continue
            slots = [free.pop(0) for _ in range(j["threads"])]
            dur = j["dur"]
            if fail_job is not None and j["id"] == fail_job and not failed_once:
                dur = 3.0  # first attempt: 503 from the datalake gateway
            running[j["id"]] = t + dur
            st[j["id"]].update(start=t, slots=slots)
            mb_used += j["mb"]
            peak_mb = max(peak_mb, mb_used)
            if j["lane"]:
                lanes[j["lane"]] += 1
        if not running:
            t = breaker_until if breaker_until > t else t + 0.1
            continue
        jid = min(running, key=running.get)
        t = running.pop(jid)
        j = jobs[jid]
        free.extend(st[jid]["slots"])
        free.sort()
        mb_used -= j["mb"]
        if j["lane"]:
            lanes[j["lane"]] -= 1
        if fail_job is not None and jid == fail_job and not failed_once:
            failed_once = True
            events.append({"t": round(t, 2), "type": "fail", "job": jid})
            breaker_until = t + 30.0
            st[jid].update(start=None, attempts=2, failed_at=round(t, 2), first_start=st[jid]["start"],
                           first_slots=st[jid]["slots"])
            continue
        st[jid]["end"] = t
        done.add(jid)
    return st, t, peak_mb, events, breaker_until


fail_job = next(j["id"] for j in jobs if j["name"] == "read municipal data" and j["c"] == 9)
sched, wall, peak_mb, events, breaker_until = simulate(jobs, True, fail_job)
_, wall_nocache, _, _, _ = simulate(jobs, False, None)
for j in jobs:
    s = sched[j["id"]]
    j.update(start=round(s["start"], 2), end=round(s["end"], 2), slots=s["slots"], attempts=s["attempts"])
    if "failed_at" in s:
        j.update(failed_at=s["failed_at"], first_start=round(s["first_start"], 2), first_slots=s["first_slots"])

steps = sum(j["steps"] for j in jobs)
summary = {
    "buildings": len(buildings), "trees": len(tree_rows), "lamps": len(lamp_rows), "chunks": N_CHUNK,
    "steps": steps, "jobs": len(jobs), "cached": sum(j["status"] == "cached" for j in jobs),
    "shared": sum(j["status"] == "shared" for j in jobs),
    "new": sum(j["status"] in ("new", "shared") for j in jobs), "grouped_steps": sum(j["steps"] for j in jobs if j["steps"] > 1),
    "groups": sum(j["steps"] > 1 for j in jobs), "wall_s": round(wall, 1), "wall_nocache_s": round(wall_nocache, 1),
    "peak_mb": peak_mb, "dsm10_jobs_pruned": sum(1 for c in chunks if c["f10"] == 0),
    "methods": {m: sum(bd["m"] == m for bd in buildings) for m in ("dsm10", "dsm50", "municipal", "const12")},
    "tree_methods": {m: sum(t[3] == m for t in tree_rows) for m in ("dsm", "census")},
    "lamp_methods": {m: sum(l[3] == m for l in lamp_rows) for m in ("dsm10", "class")},
    "chains": {k: sum(1 for c in chunks if len(c["chain"]) == n) for k, n in (("4", 4), ("3", 3), ("2", 2))},
    "breaker": {"job": fail_job, "until": round(breaker_until, 2)}, "events": events,
}
out = {
    "server": SERVER, "zones": {"no_dsm": NO_DSM, "dsm50": DSM50, "dsm10": DSM10, "study": STUDY},
    "streets": {"xs": [round(v, 1) for v in xs], "ys": [round(v, 1) for v in ys], "half": ST},
    "blocks": [[round(b["x0"], 1), round(b["y0"], 1), round(b["x1"], 1), round(b["y1"], 1), block_chunk[i], int(i in parks)]
               for i, b in enumerate(blocks)],
    "buildings": [[round(bd["x"], 1), round(bd["y"], 1), round(bd["w"], 2), round(bd["h"], 2), bd["c"],
                   ["dsm10", "dsm50", "municipal", "const12"].index(bd["m"])] for bd in buildings],
    "trees": tree_rows, "lamps": lamp_rows, "chunks": chunks, "jobs": jobs, "summary": summary,
}
(HERE / "scenario.json").write_text(json.dumps(out, separators=(",", ":")))
print(json.dumps(summary, indent=1))
print('candidates', len(cands), len(tree_c), len(lamp_c))
