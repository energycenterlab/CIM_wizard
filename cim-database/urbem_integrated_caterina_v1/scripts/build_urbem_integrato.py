"""URBEM Piemonte, climatic zone E, integrated with the other sources (URBEM structure kept).

    python scripts/build_urbem_integrato.py
    python scripts/build_urbem_integrato.py --urbem-dir data/sources/urbem
    python scripts/build_urbem_integrato.py --lang en      # English version (urbem_integrated_en/)

Reads
  data/sources/urbem/          URBEM downloads (the original .zip files or the extracted .xlsx)
  data/archetypes/uni_tr_11552.xlsx   transcription of UNI/TR 11552 (U of the variants)
  data/archetypes/archetipi_ita.xlsx  sheet "tabula" only (TABULA IT, zone E, Piemonte reference region)
Writes
  data/archetypes/urbem_integrato/<scheda>_integrato.xlsx   copy of each URBEM workbook, same sheets, rows
                                                            and columns, missing cells filled and coloured
  data/archetypes/urbem_integrato.csv   the same content in long format (";" separator, "," decimals)

One row per field of every URBEM sheet (RES_APPBLOCK, RES_SINGLE, OFF, EDUC; Piemonte, zone E;
10 construction periods each), with the URBEM columns unchanged and four integration columns:

  origine   URBEM               value from the URBEM sheet, not modified
            integrato           URBEM gives "-" or refers to a standard: value filled from another source
            da decidere         no Piemonte datum; candidate values (other zone-E regions) in "proxy"
            mancante            no Piemonte datum and no integration yet; candidates in "proxy"
            BDTRE (per unità)   geometry: taken from the building database for each spatial unit
            non usato da UWG    field that UWG does not read (ground floor, emission sub-systems...)
  valore_integrato / testo_integrato, fonte, metodo, nota, proxy

A final section "INTEGRATION FOR UWG" holds the UWG inputs that URBEM does not describe
(set-points, ventilation rates, SHGC, albedo, hot water, installed powers per m2).
Only Piemonte data, Piemonte-referenced typologies (TABULA IT) and standards are integrated;
data from other regions appear only in the "proxy" column.
"""
from __future__ import annotations

import argparse
import csv
import io
import math
import re
import sys
import zipfile
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
URBEM_DIR = ROOT / 'data' / 'sources' / 'urbem'
UNITR = ROOT / 'data' / 'archetypes' / 'uni_tr_11552.xlsx'
ARCH = ROOT / 'data' / 'archetypes' / 'archetipi_ita.xlsx'
OUT = ROOT / 'data' / 'archetypes' / 'urbem_integrato.csv'
OUT_XLSX = ROOT / 'data' / 'archetypes' / 'urbem_integrato'

SHEETS = ('RES_APPBLOCK_E_PIE', 'RES_SINGLE_E_PIE', 'OFF_E_PIE', 'EDUC_E_PIE')
PROXY = {'RES_APPBLOCK_E_PIE': ('RES_APPBLOCK_E_VAL', 'RES_APPBLOCK_E_LOM'),
         'RES_SINGLE_E_PIE': ('RES_SINGLE_E_VAL',), 'OFF_E_PIE': ('OFF_E_VAL', 'OFF_E_LOM'),
         'EDUC_E_PIE': ('EDUC_E_VAL', 'EDUC_E_LOM')}
SECTIONS = {'BUILDING GEOMETRY', 'ENVELOPE', 'GAINS and VENTILATION', 'THERMAL SYSTEMS',
            'GEOMETRY: apartments', 'GEOMETRY: rooms', 'GEOMETRY: shops'}
COLS = ['codice_archetipo', 'scheda', 'regione', 'zona', 'categoria', 'periodo', 'anno_da', 'anno_a', 'n_APE',
        'sezione', 'campo', 'simbolo', 'unita', 'media', 'dev_std', 'Q1', 'mediana', 'Q3', 'valore_testo',
        'origine', 'valore_integrato', 'testo_integrato', 'fonte', 'metodo', 'nota', 'proxy']

# ----------------------------------------------------------------------------- transcribed standards
# Every value below was checked on the standard (pages in the comments); see docs/metodologia_schede_urbem.md.
# Surface resistances (U of the UNI/TR 11552 variants): UNI EN ISO 6946:2017 Tab. 7, Rsi 0,10 / 0,13 / 0,17, Rse 0,04.
R16798 = 'UNI EN 16798-1:2019'
OCC_C = {'RES_APPBLOCK_E_PIE': (28.3, 'App. C p. 54, appartamento'), 'RES_SINGLE_E_PIE': (42.5, 'App. C p. 55, casa indipendente'),
         'OFF_E_PIE': (17.0, 'App. C p. 50, ufficio'), 'EDUC_E_PIE': (5.4, 'App. C p. 46, scuola')}          # m2 per person
OCC_A19 = {'RES_APPBLOCK_E_PIE': 'nota a): 2 persone per monolocale/bilocale + 1 o 2 per camera',
           'RES_SINGLE_E_PIE': 'nota a)', 'OFF_E_PIE': '0,1 persone/m² (uffici piccoli)', 'EDUC_E_PIE': '0,52 persone/m² (primaria)'}
EQUIP_C = {'RES_APPBLOCK_E_PIE': (3.0, 'App. C p. 54'), 'RES_SINGLE_E_PIE': (2.4, 'App. C p. 55'),
           'OFF_E_PIE': (12.0, 'App. C p. 50'), 'EDUC_E_PIE': (8.0, 'App. C p. 46')}                        # W/m2
QP_QB = {'RES_APPBLOCK_E_PIE': (7.0, 0.0, 'Tab. A.11 / A.12'), 'RES_SINGLE_E_PIE': (7.0, 0.0, 'Tab. A.11 / A.12'),
         'OFF_E_PIE': (7.5, 0.40, 'Tab. A.6 / A.7b'), 'EDUC_E_PIE': (6.0, 0.50, 'Tab. A.6 / A.7b')}         # cat. II, low-emitting
# UNI EN 15193-1:2021: residential B.10 + B.11 (typical apartment, area medium), non residential C.2
RES_LIGHT = 17.5          # W/m2, archetipi_ita.xlsx sheet illuminazione, sez. C (B.10/B.11, alloggio tipo 54 m2)
P_LX = 0.026              # W/(m2 lx), prospetto C.1, k = 1,5, flusso diretto (10 %)
F_L = {'T26': 0.95, 'LED': 0.86}  # prospetto B.9
MF = {'T26': 0.8, 'LED': 0.7}     # prospetto B.8
E_TASK = 500.0            # lx, UNI EN 16798-1 B.5 prosp. B.18 (uffici, aule) and App. C
# UNI/TS 11300-2:2019, prospetti 25-28 (% on PCI) and the choices of archetipi_ita.xlsx, impianti sez. F
ETA_CEN = {'C1': 86 - 2 - 1 - 1 - 2, 'C2': 86 - 2 - 1 - 1 - 2, 'C3': 86 - 2 - 1 - 1 - 2, 'C4': 90 - 1 - 1, 'C5': 90}
ETA_AUT = {'C1': 84 - 2 - 2 - 2, 'C2': 84 - 2 - 2 - 2, 'C3': 93 - 2 - 1, 'C4': 93 - 2 - 1, 'C5': 93 - 2}
ETA_CON = {'C1': 101 - 4, 'C2': 101 - 4, 'C3': 101 - 3, 'C4': 101 - 2, 'C5': 101}
PCI_PCS = {'gas': 9.94 / 11.07, 'gpl': 25.988 / 28.279, 'gasolio': 11.87 / 12.46, 'biomassa': 0.92}   # prosp. B.19 (biomassa: tipico)
DM_TAB8 = {'tlr': 0.97, 'biomassa': 0.72, 'resistenza': 1.00, 'pdc': 3.00, 'frigo': 2.50}            # DM 26/06/2015 App. A Tab. 8
COND_2011 = 0.7           # share of condensing boilers after 2011 (Reg. UE 813/2013: condensing from 2015), decision
# UNI/TS 11300-2 prospetti 30-31 (hot water), DPR 74/2013, CEN/TR 16798-2 Tab. C.7, UNI/TS 11300-1 par. 14.2
DHW_A, DHW_B = 1.067, 36.67     # prospetto 30, 50 < Su <= 200
ALPHA = {'chiaro': 0.3, 'medio': 0.6, 'scuro': 0.9}
CRRC_TILE = 0.26                # CRRC Rated Products Directory, tegole in laterizio, Q1 a 3 anni (n = 50)
CLASSES = ((1945, 'C1'), (1970, 'C2'), (1990, 'C3'), (2005, 'C4'), (9999, 'C5'))


def cls(year):
    return next(c for lim, c in CLASSES if year <= lim)


def insulation_level(year):
    return 'nessuno' if year < 1971 else ('basso' if year < 1991 else ('medio' if year < 2011 else 'alto'))


# ----------------------------------------------------------------------------- reading URBEM
RAW = {}


def _workbooks(urbem_dir: Path):
    """Yield (name, workbook) for every URBEM xlsx, inside zip files or extracted (raw bytes kept in RAW)."""
    seen = set()
    for p in sorted(urbem_dir.rglob('*')):
        if p.suffix.lower() == '.zip':
            with zipfile.ZipFile(p) as z:
                for n in z.namelist():
                    stem = Path(n).stem
                    if n.lower().endswith('.xlsx') and stem not in seen and not n.startswith('__MACOSX'):
                        seen.add(stem)
                        RAW[stem] = z.read(n)
                        yield stem, load_workbook(io.BytesIO(RAW[stem]), data_only=True)
        elif p.suffix.lower() == '.xlsx' and p.stem not in seen:
            seen.add(p.stem)
            RAW[p.stem] = p.read_bytes()
            yield p.stem, load_workbook(p, data_only=True)


def _num(x):
    if isinstance(x, (int, float)):
        return float(x)
    try:
        return float(str(x).replace(',', '.'))
    except (TypeError, ValueError):
        return None


# Fixed row layout of the URBEM sheets (identical in all templates; in some sheets the label
# cell is overwritten by the value, e.g. OFF_E_PIE row 26): labels come from this map.
LAYOUT = {
    11: ('BUILDING GEOMETRY', 'Number of floors'), 12: ('BUILDING GEOMETRY', 'Gross height'),
    13: ('BUILDING GEOMETRY', 'Footprint area'), 14: ('BUILDING GEOMETRY', 'Heated gross floor area'),
    15: ('BUILDING GEOMETRY', 'Heated net floor area'), 16: ('BUILDING GEOMETRY', 'Heated gross volume'),
    17: ('BUILDING GEOMETRY', 'Heated net volume'), 18: ('BUILDING GEOMETRY', 'Compactness ratio'),
    19: ('BUILDING GEOMETRY', 'WWR – North orientation'), 20: ('BUILDING GEOMETRY', 'WWR – South orientation'),
    21: ('BUILDING GEOMETRY', 'WWR – East orientation'), 22: ('BUILDING GEOMETRY', 'WWR – West orientation'),
    23: ('BUILDING GEOMETRY', 'Window to useful floor area ratio'),
    24: ('ENVELOPE', 'Roof type'), 25: ('ENVELOPE', 'U-value of the roof'), 26: ('ENVELOPE', 'External walls type'),
    27: ('ENVELOPE', 'U-value of the wall'), 28: ('ENVELOPE', 'Slab on ground floor type'),
    29: ('ENVELOPE', 'U-value of the floor'), 30: ('ENVELOPE', 'Windows type'), 31: ('ENVELOPE', 'U-value of the windows'),
    32: ('ENVELOPE', 'Shading system type'),
    33: ('GAINS and VENTILATION', 'Occupancy density *'), 34: ('GAINS and VENTILATION', 'Lighting power density *'),
    35: ('GAINS and VENTILATION', 'Equipment power density *'), 36: ('GAINS and VENTILATION', 'Type of ventilation'),
    37: ('GAINS and VENTILATION', 'Air exchange rate *'),
    38: ('THERMAL SYSTEMS', 'Heating system type'), 39: ('THERMAL SYSTEMS', 'Heating generator'),
    40: ('THERMAL SYSTEMS', 'Daily operating time of the heating system *'), 41: ('THERMAL SYSTEMS', 'Energy carrier'),
    42: ('THERMAL SYSTEMS', 'Heating emission sub-system'), 43: ('THERMAL SYSTEMS', 'Cooling system type'),
    44: ('THERMAL SYSTEMS', 'Daily operating time of the cooling system *'), 45: ('THERMAL SYSTEMS', 'Cooling emission sub-system'),
    46: ('THERMAL SYSTEMS', 'DHW system type'), 47: ('THERMAL SYSTEMS', 'DHW generator'),
    52: ('GEOMETRY: apartments', 'Inter-storey height'), 53: ('GEOMETRY: apartments', 'Heated gross floor area'),
    54: ('GEOMETRY: apartments', 'Heated net floor area'), 55: ('GEOMETRY: apartments', 'Heated gross volume'),
    56: ('GEOMETRY: apartments', 'Heated net volume'),
    57: ('ADDITIONAL DATA', 'Heating efficiency or COP'), 58: ('ADDITIONAL DATA', 'Total heating power *'),
    59: ('ADDITIONAL DATA', 'Cooling efficiency or EER'), 60: ('ADDITIONAL DATA', 'Total cooling power *'),
    61: ('ADDITIONAL DATA', 'Temperature of DHW'), 62: ('ADDITIONAL DATA', 'DHW system power *'),
}
UNITS = {'-', 'm', 'm2', 'm3', 'm-1', 'W/(m2·K)', 'person/m2', 'W/m2', 'h-1', 'h', 'kW', '°C'}


def raw_label_ok(ws, r, label):
    v = ws.cell(r, 2).value
    return isinstance(v, str) and v.strip().rstrip('*').strip().lower().startswith(label.rstrip(' *').lower()[:18])


def parse_sheet(ws):
    """URBEM sheet -> (header dict, list of field dicts in the URBEM order)."""
    head, desc = {}, []
    for r in range(1, 10):
        v = [ws.cell(r, c).value for c in range(1, 16)]
        v = [x for x in v if x is not None and str(x).strip() != '']
        for i, x in enumerate(v):
            for key in ('Region:', 'Archetype code:', 'Building category:', 'Period of construction:',
                        'Climatic zone:', 'Number of records:'):
                if str(x).strip() == key and i + 1 < len(v):
                    head[key[:-1]] = v[i + 1]
            if isinstance(x, str) and (x.startswith('External walls:') or x.startswith('Roof slabs:')):
                desc.append(re.sub(r'\s+', ' ', x.strip()))
    head['Description'] = ' '.join(desc)
    if ws.cell(52, 1).value and 'apartments' not in str(ws.cell(52, 1).value):
        layout = {k: (('GEOMETRY' if s == 'GEOMETRY: apartments' else s), n) for k, (s, n) in LAYOUT.items()}
    else:
        layout = LAYOUT
    fields = []
    for r, (sec, label) in layout.items():
        cells = [ws.cell(r, c).value for c in range(2, 16)]
        cells = [x for x in cells if x is not None and str(x).strip() != '']
        if cells and isinstance(cells[0], str) and cells[0].strip().rstrip('*').strip().lower().startswith(label.rstrip(' *').lower()[:18]):
            cells = cells[1:]                       # drop the label when it is there
        f = dict(sezione=sec, campo=label, simbolo=None, unita=None, media=None, dev_std=None, Q1=None,
                 mediana=None, Q3=None, valore_testo=None, row=r, label_ok=bool(raw_label_ok(ws, r, label)))
        texts, nums = [], []
        for x in cells:
            n = _num(x)
            if n is not None:
                nums.append(n)
            elif isinstance(x, str):
                x = x.strip()
                if x == '-':
                    continue
                if x in UNITS and f['unita'] is None and f['simbolo'] is not None:
                    f['unita'] = x
                elif f['simbolo'] is None and len(x) <= 20 and not x.startswith(('UNI', 'This')) and '%' not in x and x != '-':
                    f['simbolo'] = x
                else:
                    texts.append(x)
        for k, n in zip(('media', 'dev_std', 'Q1', 'mediana', 'Q3'), nums):
            f[k] = n
        if texts:
            f['valore_testo'] = texts[0]
        fields.append(f)
    return head, fields


def years(period):
    m = re.match(r'^-(\d{4})$', period)
    if m:
        return 1800, int(m.group(1))
    m = re.match(r'^(\d{4})-(\d{4})?$', period)
    if m:
        return int(m.group(1)), int(m.group(2)) if m.group(2) else 2100
    raise ValueError(period)


def shares(text):
    out = {}
    for part in re.split(r'[;,](?=\s*[A-Za-z])', text or ''):
        m = re.match(r'\s*(.+?):\s*(\d+(?:\.\d+)?)%\s*$', part)
        if m:
            out[m.group(1).strip().lower()] = out.get(m.group(1).strip().lower(), 0) + float(m.group(2)) / 100
    return out


GEN_ALIAS = {'traditional boiler': 'caldaia tradizionale', 'condensing boiler': 'caldaia a condensazione',
             'boiler (unknown type)': 'caldaia (tipo non noto)', 'boiler (unknown)': 'caldaia (tipo non noto)', 'heat exchanger of district heating/cooling': 'teleriscaldamento',
             'heat exchanger of district heating': 'teleriscaldamento', 'dhc': 'teleriscaldamento',
             'air-source heat pump': 'pompa di calore', 'air source heat pump': 'pompa di calore',
             'water-source heat pump': 'pompa di calore', 'ground-source heat pump': 'pompa di calore',
             'fireplace': 'camino / stufa', 'unknown': 'non noto'}


# ----------------------------------------------------------------------------- other sources
def read_unitr(path):
    wb = load_workbook(path, data_only=True)
    var = {}
    for r in wb['verifica_U'].iter_rows(min_row=2, values_only=True):
        if r[0] and isinstance(r[7], (int, float)):
            var.setdefault(r[0], []).append((r[1], float(r[7])))
    return var


def read_tabula(path):
    wb = load_workbook(path, data_only=True)
    return {r[0]: dict(elemento=r[1], descr=r[2], periodo=r[3], U=r[4], g=r[5])
            for r in wb['tabula'].iter_rows(min_row=2, values_only=True) if r[0] is not None and r[4] is not None}


# TABULA component for each UNI/TR code and insulation level (TABULA IT, zone E)
TAB_WALL = {('MLP01', 'nessuno'): 30, ('MCV01', 'nessuno'): 32, ('MCV02', 'basso'): 39, ('MCV02', 'medio'): 45,
            ('MCV02', 'alto'): 50, ('MPF03', 'medio'): 48}
TAB_ROOF = {('SOL06', 'nessuno'): 19, ('SOL04', 'nessuno'): 20, ('SOL04', 'basso'): 21, ('SOL04', 'medio'): 22,
            ('SOL04', 'alto'): 23, ('CIN05', 'nessuno'): 1, ('COP01', 'nessuno'): 3, ('COP01', 'basso'): 6,
            ('COP03', 'basso'): 6, ('COP03', 'medio'): 9, ('COP03', 'alto'): 12}


def u_from_code(code, level, kind, unitr, tabula):
    """U for a UNI/TR code at an insulation level, with TABULA choosing the variant."""
    tid = (TAB_WALL if kind == 'wall' else TAB_ROOF).get((code, level))
    if tid is None or code not in unitr:
        return None, f'nessuna corrispondenza TABULA per {code} ({level})'
    ut = float(tabula[tid]['U'])
    vs = unitr[code]
    lo, hi = min(u for _, u in vs), max(u for _, u in vs)
    if code == 'MCV02':                     # insulation 2-12 cm in the cavity (lambda 0,045)
        r2 = 1 / 0.67
        if ut >= 0.67:
            return 0.67, f'MCV02 variante 2-8-2-25-2 (U 0,67): TABULA id {tid} = {ut:.2f} oltre il campo della scheda'
        d = 0.02 + (1 / ut - r2) * 0.045
        return ut, f'MCV02 con isolante {100 * d:.1f} cm per la U TABULA id {tid} ({ut:.2f})'
    if lo * 0.97 <= ut <= hi * 1.03:
        name, u = min(vs, key=lambda x: abs(x[1] - ut))
        return u, f'{code} variante {name} (U norma {u:.2f}), la più vicina a TABULA id {tid} ({ut:.2f})'
    if ut < lo:
        return ut, f'{code} + isolante: TABULA id {tid} ({ut:.2f}) sotto il campo della scheda ({lo:.2f}-{hi:.2f})'
    return hi, f'{code} variante con U massima ({hi:.2f}); TABULA id {tid} = {ut:.2f}'


def codes(desc, which):
    """UNI/TR codes cited by URBEM for walls or roof slabs, in the order given (first = prevalent)."""
    part = re.split(r'Roof slabs:', desc or '')
    txt = part[0] if which == 'wall' else (part[1] if len(part) > 1 else '')
    return re.findall(r'cod\.\s*([A-Z]{3}\d{2})', txt)


def eta(aut, carriers, cond, cl):
    """Heating generation efficiency on PCS, harmonic mean over carriers (archetipi_ita.xlsx impianti sez. H)."""
    ec, ea, en = ETA_CEN[cl] / 100, ETA_AUT[cl] / 100, ETA_CON[cl] / 100
    gas_pci = 1 / ((1 - cond) * (aut / ea + (1 - aut) / ec) + cond / en)
    el = DM_TAB8['pdc'] if cl == 'C5' else DM_TAB8['resistenza']
    e = {'natural gas': gas_pci * PCI_PCS['gas'], 'lpg': gas_pci * PCI_PCS['gpl'], 'gas oil': ec * PCI_PCS['gasolio'],
         'electricity': el, 'district heating': DM_TAB8['tlr'], 'solid biomass': DM_TAB8['biomassa'] * PCI_PCS['biomassa']}
    q = {k: v for k, v in carriers.items() if k in e}
    tot = sum(q.values())
    return tot / sum(v / e[k] for k, v in q.items()) if tot else None


# ----------------------------------------------------------------------------- zone-E proxies
# Same climatic zone, priority by geographic proximity to Piemonte:
#   tier 1 = regions bordering Piemonte (Valle d'Aosta, Liguria, Lombardia), tier 2 = Trentino, tier 3 = others.
# Within a tier the periods overlapping the Piemonte period are averaged, weighted by number of EPCs x overlap.
TIER = {'VAL': 1, 'LIG': 1, 'LOM': 1, 'TN': 2, 'CAL': 3}
MIN_N = 20          # minimum weighted number of EPCs to accept a tier; otherwise the next tier is added


def proxy_candidates(sheet, books):
    key = sheet.rsplit('_', 1)[0]                     # e.g. RES_APPBLOCK_E
    out = []
    for name, wb in books.items():
        if name.rsplit('_', 1)[0] == key and name != sheet and name.rsplit('_', 1)[1] in TIER:
            for ws in wb:
                try:
                    a, b = years(ws.title)
                except ValueError:
                    continue
                head, fields = parse_sheet(ws)
                n = _num(head.get('Number of records')) or 0
                out.append(dict(region=name.rsplit('_', 1)[1], name=f'{name} {ws.title}', a=a, b=min(b, 2023), n=n,
                                fields={f['campo']: f for f in fields}))
    return out


def proxy_summary(cands, y0, y1, field, numeric=False, require=None):
    y1 = min(y1, 2023)
    used, tiers = [], sorted({TIER[c['region']] for c in cands})
    for t in tiers:
        for c in cands:
            if TIER[c['region']] != t:
                continue
            ov = min(y1, c['b']) - max(y0, c['a']) + 1
            f = c['fields'].get(field)
            if ov <= 0 or f is None:
                continue
            val = f['media'] if numeric else shares(f['valore_testo'])
            if val in (None, {}) or (numeric and not isinstance(val, float)):
                continue
            if require and require not in val:
                continue                               # e.g. cooling shares without the "Absent" entry
            used.append((c, c['n'] * ov / (c['b'] - c['a'] + 1), val))
        if sum(w for _, w, _ in used) >= MIN_N:
            break
    if not used:
        return None
    wt = sum(w for _, w, _ in used)
    if numeric:
        v = sum(w * x for _, w, x in used) / wt
    else:
        v = {}
        for _, w, d in used:
            for k, x in d.items():
                k = GEN_ALIAS.get(k, k)
                v[k] = v.get(k, 0) + w * x / wt
    src = '; '.join(f'{c["name"]} (n {c["n"]:.0f}, peso {w:.0f})' for c, w, _ in used)
    return dict(value=v, n=wt, tier=max(TIER[c['region']] for c, _, _ in used), sources=src)


def proxy_wide(cands, y0, y1, field, numeric=False, require=None):
    """proxy_summary on the period; if empty, on windows widened by 10-year steps (nearest periods)."""
    for pad in (0, 10, 20, 40, 200):
        ps = proxy_summary(cands, y0 - pad, y1 + pad, field, numeric, require)
        if ps:
            ps['pad'] = pad
            return ps
    return None


def fmt_shares(d):
    return '; '.join(f'{k}: {100 * x:.0f}%' for k, x in sorted(d.items(), key=lambda kv: -kv[1]) if x >= 0.005)


# ----------------------------------------------------------------------------- integration
def integrate(sheet, period, head, fields, unitr, tabula, proxy_rows, cands=()):
    y0, y1 = years(period)
    cl, lev = cls(y0), insulation_level(y0)
    desc = head.get('Description', '')
    by = {(f['sezione'], f['campo']): f for f in fields}
    get = lambda sec, name: next((f for (s, c), f in by.items() if c.startswith(name) and (sec is None or s == sec)), None)

    def proxy(field):
        out = []
        for psheet, prow in proxy_rows:
            p = next((f for f in prow if f['campo'].startswith(field)), None)
            if p and (p['media'] is not None or (p['valore_testo'] and p['valore_testo'] != '-')):
                val = p['valore_testo'] if p['media'] is None else f'{p["media"]:.2f} (mediana {p["mediana"]})'
                out.append(f'{psheet}: {val}')
        return '; '.join(out) or None

    for f in fields:
        f.update(origine='URBEM', valore_integrato=None, testo_integrato=None, fonte=None, metodo=None, nota=None, proxy=None)
        empty = f['media'] is None and (f['valore_testo'] in (None, '-'))
        refers = f['valore_testo'] and (f['valore_testo'].startswith('UNI EN') or 'datasheets' in f['valore_testo'])
        if not (empty or refers):
            continue
        name, sec = f['campo'], f['sezione']
        if sec in ('BUILDING GEOMETRY', 'GEOMETRY: apartments', 'GEOMETRY') and not name.startswith('Window to useful'):
            f['origine'] = 'BDTRE (per unità)'
            f['metodo'] = 'geometria dal database edifici per ogni unità spaziale'
            continue
        if name.startswith(('Slab on ground', 'U-value of the floor', 'Heating emission', 'Cooling emission',
                            'Shading system', 'DHW generator', 'Windows type')):
            f['origine'] = 'non usato da UWG'
            f['nota'] = 'UWG non ha il solaio a terra né i sottosistemi di emissione; ACS con lo stesso rendimento del riscaldamento'
            continue
        if name == 'Roof type':
            c = codes(desc, 'roof')
            if not c and sheet in ('OFF_E_PIE', 'EDUC_E_PIE'):
                c = ['CIN05'] if y0 < 1931 else (['COP01'] if y0 < 1971 else ['COP03'])
                f.update(origine='integrato', testo_integrato=c[0], fonte='UNI/TR 11552:2014, tabella di diffusione Piemonte (p. 40)',
                         metodo='nessuna descrizione URBEM: tipo di copertura diffuso nel periodo')
                continue
            if c:
                f.update(origine='integrato', testo_integrato=' / '.join(c), fonte='URBEM, descrizione della scheda',
                         metodo='codice UNI/TR 11552 citato nella descrizione (il primo è il prevalente)')
            else:
                f.update(origine='mancante', proxy=proxy('Roof type'))
            continue
        if name.startswith('U-value of the wall') or name.startswith('U-value of the roof'):
            kind = 'wall' if 'wall' in name else 'roof'
            c = codes(desc, kind)
            if not c and kind == 'wall':
                wt = shares((get('ENVELOPE', 'External walls type') or {}).get('valore_testo'))
                if wt:
                    main = max(wt, key=wt.get)
                    c = {'solid brick masonry': ['MLP01'], 'hollow brick masonry': ['MCV01' if y0 < 1971 else 'MCV02']}.get(main, [])
                    if c:
                        f['nota'] = f'tipo prevalente URBEM "{main}" ({100 * wt[main]:.0f}%) → codice delle schede condomini dello stesso periodo'
            if not c and sheet in ('OFF_E_PIE', 'EDUC_E_PIE'):
                # no URBEM description: UNI/TR 11552 diffusion table for Piemonte (p. 39-40)
                if kind == 'roof':
                    c = ['CIN05'] if y0 < 1931 else (['COP01'] if y0 < 1971 else ['COP03'])
                else:
                    c = ['MLP01'] if y0 < 1946 else (['MCV01'] if y0 < 1971 else ['MCV02'])
                f['nota'] = ('nessuna descrizione URBEM: codice dalla tabella di diffusione Piemonte della UNI/TR 11552 '
                             '(CIN05 fino al 1950, COP01 1930-1975, COP03 1976-2005) / codice delle schede condomini dello stesso periodo')
            if not c:
                f.update(origine='mancante', proxy=proxy(name))
                continue
            u, how = u_from_code(c[0], lev if c[0] not in ('MLP01', 'MCV01', 'SOL06', 'CIN05') else 'nessuno', kind, unitr, tabula)
            if u is None:
                f.update(origine='mancante', nota=how, proxy=proxy(name))
                continue
            dm = 0.30 if kind == 'wall' else 0.26     # DM 26/06/2015 App. B Tab. 1-2, zone E (2015)
            lev_u = 'alto' if u < 1.2 * dm else ('basso' if u > 2 * dm else 'medio')
            f.update(origine='integrato', valore_integrato=round(u, 2), fonte='UNI/TR 11552:2014 + TABULA IT (zona E, Piemonte)',
                     metodo=f'codice {c[0]}: {how}; livello di isolamento secondo URBEM Annex 2: {lev_u}', proxy=proxy(name))
            continue
        if name.startswith('Occupancy density'):
            m2, ref = OCC_C[sheet]
            f.update(origine='integrato', valore_integrato=round(1 / m2, 4), fonte=f'{R16798}, {ref}',
                     metodo=f'densità media di edificio per il calcolo energetico: 1/{m2} m² per persona',
                     nota=f'Tab. A.19 (progetto dei locali): {OCC_A19[sheet]}')
            continue
        if name.startswith('Equipment power'):
            w, ref = EQUIP_C[sheet]
            f.update(origine='integrato', valore_integrato=w, fonte=f'{R16798}, {ref}',
                     metodo='potenza massima; profilo orario nella stessa pagina',
                     nota='URBEM rimanda ad A.8.3: il prospetto nazionale 22 (p. 31) è vuoto, valgono i valori predefiniti')
            continue
        if name.startswith('Lighting power'):
            if sheet.startswith('RES'):
                f.update(origine='integrato', valore_integrato=RES_LIGHT, fonte='UNI EN 15193-1:2021, C.3 e prospetti B.10-B.11',
                         metodo='somma delle potenze dei locali di un alloggio tipo / superficie')
            else:
                tech = 'LED' if y0 >= 2006 else 'T26'
                p = P_LX * E_TASK * (0.8 / MF[tech]) * F_L[tech]
                f.update(origine='integrato', valore_integrato=round(p, 2), fonte='UNI EN 15193-1:2021, App. C (C.1, B.8, B.9)',
                         metodo=f'P_j,lx {P_LX} (k 1,5, diretto) × {E_TASK:.0f} lx × 0,8/MF × F_L ({tech})')
            continue
        tierlab = {1: 'regioni confinanti (VAL, LIG, LOM)', 2: 'regioni confinanti + Trentino', 3: 'zona E, anche regioni lontane'}
        if name.startswith('Air exchange'):
            ps = proxy_wide(cands, y0, y1, 'Air exchange rate *', numeric=True)
            if ps:
                ext = f'; nessuna scheda per il periodo: esteso ai periodi entro ±{ps["pad"]} anni' if ps['pad'] else ''
                f.update(origine='proxy zona E', valore_integrato=round(ps['value'], 2), fonte='URBEM, zona E: ' + tierlab[ps['tier']],
                         metodo=f'media pesata sul numero di APE dei periodi sovrapposti (n pesato {ps["n"]:.0f}){ext}', proxy=ps['sources'])
            else:
                f.update(origine='da decidere', nota='nessuna scheda di zona E con il dato')
            continue
        if name.startswith('Type of ventilation'):
            ps = proxy_wide(cands, y0, y1, 'Type of ventilation')
            if ps:
                ext = f'; esteso ai periodi entro ±{ps["pad"]} anni' if ps['pad'] else ''
                f.update(origine='proxy zona E', testo_integrato=fmt_shares(ps['value']), fonte='URBEM, zona E: ' + tierlab[ps['tier']],
                         metodo=f'quote pesate sul numero di APE (n pesato {ps["n"]:.0f}){ext}', proxy=ps['sources'])
            else:
                f.update(origine='da decidere', nota='nessuna scheda di zona E con il dato')
            continue
        if name.startswith('Heating generator'):
            ps = proxy_summary(cands, y0, y1, 'Heating generator')
            if ps:
                f.update(origine='proxy zona E', testo_integrato=fmt_shares(ps['value']), fonte='URBEM, zona E: ' + tierlab[ps['tier']],
                         metodo=f'quote pesate sul numero di APE (n pesato {ps["n"]:.0f})', proxy=ps['sources'])
            else:
                f.update(origine='da decidere', nota='nessuna scheda di zona E con il dato')
            continue
        if name.startswith('Heating efficiency'):
            hs = get('THERMAL SYSTEMS', 'Heating system type')
            ec = get('THERMAL SYSTEMS', 'Energy carrier')
            aut = shares(hs and hs['valore_testo']).get('autonomous', 0.0 if sheet != 'RES_SINGLE_E_PIE' else 1.0)
            if sheet in ('OFF_E_PIE', 'EDUC_E_PIE'):
                aut = 0.0      # non residential: "Autonomous" = plant of the whole building -> central boiler (prosp. 27)
            car = shares(ec and ec['valore_testo'])
            if not car:
                f.update(origine='mancante', nota='vettori energetici non riportati nella scheda', proxy=proxy('Energy carrier'))
                continue
            ps, boilers, g = None, 0, {}
            for pad in (0, 10, 20, 40):
                ps = proxy_summary(cands, y0 - pad, y1 + pad, 'Heating generator')
                g = ps['value'] if ps else {}
                boilers = g.get('caldaia tradizionale', 0) + g.get('caldaia a condensazione', 0)
                if boilers > 0:
                    break
            if boilers > 0:
                cond = g.get('caldaia a condensazione', 0) / boilers
                note = (f'quota di condensazione {cond:.0%} tra le caldaie di tipo noto, dalle schede di zona E '
                        f'({ps["sources"][:120]}...); le caldaie di tipo non noto si assumono con la stessa ripartizione')
                orig = 'proxy zona E'
            else:
                cond = COND_2011 if y0 >= 2011 else 0.0
                note = f'quota di condensazione {cond:.0%} (nessun dato di zona E sul generatore)'
                orig = 'integrato' if y0 >= 2011 else 'da decidere'
            e0 = eta(aut, car, cond, cl)
            f.update(origine=orig, valore_integrato=round(e0, 3),
                     fonte='UNI/TS 11300-2:2019 prosp. 25-28 e B.19; DM 26/06/2015 App. A Tab. 8',
                     metodo=(f'media armonica sui vettori URBEM, autonomo {aut:.0%}, classe {cl}, su PCS'
                             + ('; non residenziale: centrale termica dell\'edificio (prosp. 27)' if sheet in ('OFF_E_PIE', 'EDUC_E_PIE') else '')
                             + '; URBEM (Guidelines par. 4) lascia il rendimento all\'operatore'), nota=note,
                     proxy=proxy('Heating generator'))
            continue
        if name.startswith('Cooling efficiency'):
            f.update(origine='integrato', valore_integrato=DM_TAB8['frigo'], fonte='DM 26/06/2015, App. A, Tab. 8',
                     metodo='macchina frigorifera elettrica, efficienza media stagionale')
            continue
        if name.startswith('Cooling system type'):
            on = sheet == 'OFF_E_PIE'
            pc = proxy_summary(cands, y0, y1, 'Cooling system type', require='absent')
            ev = ''
            if pc:
                known = {k: v for k, v in pc['value'].items() if k != 'unknown'}
                tot = sum(known.values())
                if tot >= 0.3:
                    ev = (f'; zona E (schede con la voce "Absent"): impianto presente nel {100 * (1 - known.get("absent", 0) / tot):.0f}% '
                          f'degli APE con dato noto ({pc["sources"][:100]}...)')
                else:
                    ev = '; zona E: dato quasi sempre non noto, non utilizzabile'
            on = False
            why = {'EDUC_E_PIE': 'potenze frigorifere URBEM quasi nulle (circa 20 W/m²)',
                   'OFF_E_PIE': 'maggioranza degli uffici di zona E senza impianto; uffici climatizzati come analisi di sensitività'
                   }.get(sheet, 'residenziale: condizionatori sparsi non rappresentati')
            f.update(origine='integrato', testo_integrato='assente', fonte='URBEM zona E (regioni confinanti) e decisione', nota=why + ev)
            continue
        if name.startswith('Daily operating time of the cooling'):
            f.update(origine='non usato da UWG', nota='raffrescamento assente nello scenario base (uffici climatizzati: sensitività, profilo UNI EN 16798-1 App. C)')
            continue
        if name.startswith(('Total heating power', 'Total cooling power', 'DHW system power', 'Heating system type',
                            'Energy carrier', 'Window to useful', 'U-value of the windows', 'External walls type',
                            'DHW system type', 'Daily operating time of the heating')):
            f.update(origine='mancante', proxy=proxy(name))
            continue
        f.update(origine='mancante', proxy=proxy(name))

    # --- section for UWG inputs that URBEM does not describe
    extra = []

    def add(campo, unita, valore=None, testo=None, fonte=None, metodo=None, nota=None, origine='integrato', prox=None):
        extra.append(dict(sezione='INTEGRATION FOR UWG', campo=campo, simbolo=None, unita=unita, media=None, dev_std=None,
                          Q1=None, mediana=None, Q3=None, valore_testo=None, origine=origine, valore_integrato=valore,
                          testo_integrato=testo, fonte=fonte, metodo=metodo, nota=nota, proxy=prox))

    add('Heating set-point, occupied hours', '°C', 20.0, fonte='DPR 74/2013, art. 3, c. 1',
        metodo='valore massimo di legge (senza tolleranza)')
    add('Heating set-point, setback', '°C', 16.0, fonte='DPR 74/2013, art. 4, c. 6, lett. e)')
    add('Heating hours and window', '-', testo='14 h/giorno tra le 5 e le 23; 15/10-15/4', fonte='DPR 74/2013, art. 4, c. 2 e 4',
        nota='UWG non ha mesi: riscalda solo con canyon < 15 °C')
    add('Cooling set-point', '°C', 26.0, fonte='DPR 74/2013, art. 3, c. 2')
    qp, qb, ref = QP_QB[sheet]
    add('Ventilation rate per person q_p', 'l/(s·persona)', qp, fonte=f'{R16798}, App. naz. {ref.split(" / ")[0]}', metodo='categoria II')
    add('Ventilation rate per m² q_B', 'l/(s·m²)', qb, fonte=f'{R16798}, App. naz. {ref.split(" / ")[1]}', metodo='categoria II, edificio a bassa emissione')
    add('Occupant heat, total / latent fraction', 'W/persona, -', 118.3, testo='latente 0,321', fonte='CEN/TR 16798-2:2019, Tab. C.7',
        nota='parametro globale di UWG')
    g = 0.85 if y0 < 1976 else (0.75 if y0 < 2006 else 0.67)
    add('Window solar factor g (SHGC)', '-', g, fonte='TABULA IT, finestre W1-W7 (zona E, Piemonte)',
        metodo='vetro singolo fino al 1975, doppio 1976-2005, basso emissivo dal 2006')
    pitched = sheet == 'RES_APPBLOCK_E_PIE' or (sheet == 'RES_SINGLE_E_PIE' and 'CIN' in ' '.join(codes(desc, 'roof'))[:5])
    add('Roof albedo', '-', CRRC_TILE if pitched else round(1 - ALPHA['scuro'], 2),
        fonte='CRRC Rated Products Directory (tegole in laterizio, Q1 a 3 anni)' if pitched else 'UNI/TS 11300-1:2014, par. 14.2 (colore scuro)',
        metodo='tetto a falda in coppi' if pitched else 'copertura piana in guaina bituminosa', nota='classe di colore ipotizzata' if not pitched else None)
    add('Wall albedo', '-', round(1 - ALPHA['medio'], 2), fonte='UNI/TS 11300-1:2014, par. 14.2 (colore medio)',
        nota='intonaci e laterizio: classe di colore ipotizzata')
    add('Surface emissivity', '-', 0.9, fonte='UNI EN ISO 6946:2017, Annex C.1 ("ε = 0,9 is usually appropriate for internal and external surfaces")',
        nota='stesso ε usato per le resistenze superficiali della Tab. 7; coerente con le misure CRRC (tegole 0,86, lamiera 0,83, calcestruzzo 0,92)')
    # hot water (UNI/TS 11300-2 prospetti 30-31), installed powers per m2 (URBEM)
    an = get('GEOMETRY: apartments', 'Heated net floor area') if sheet == 'RES_APPBLOCK_E_PIE' else get('BUILDING GEOMETRY', 'Heated net floor area')
    if sheet == 'RES_APPBLOCK_E_PIE' and not (an and an['mediana']):
        an = get('BUILDING GEOMETRY', 'Heated net floor area')
    su = an and an['mediana']
    if sheet.startswith('RES') and su:
        v = (DHW_A * su + DHW_B) / su
        add('Domestic hot water, daily volume', 'l/(m²·giorno)', round(v, 3), fonte='UNI/TS 11300-2:2019, prospetto 30',
            metodo=f'V = a·Su + b con Su = mediana URBEM {su:.1f} m²')
    elif sheet == 'OFF_E_PIE':
        add('Domestic hot water, daily volume', 'l/(m²·giorno)', 0.2, fonte='UNI/TS 11300-2:2019, prospetto 31 (uffici)')
    elif sheet == 'EDUC_E_PIE':
        add('Domestic hot water, daily volume', 'l/(m²·giorno)', round(0.2 / OCC_C[sheet][0], 3), fonte='UNI/TS 11300-2:2019, prospetto 31 (scuole)',
            metodo='0,2 l per allievo × allievi/m² (UNI EN 16798-1 App. C)')
    else:
        add('Domestic hot water, daily volume', 'l/(m²·giorno)', origine='mancante', nota='superficie non riportata')
    for lab, key in (('Heating capacity per m²', 'Total heating power'), ('Cooling capacity per m²', 'Total cooling power')):
        p = get(None, key)
        if p and p['mediana'] and su:
            add(lab, 'W/m²', round(1000 * p['mediana'] / su, 1), fonte='URBEM Piemonte (questa scheda)',
                metodo=f'mediana della potenza / mediana della superficie netta ({su:.1f} m²)', origine='integrato')
        else:
            add(lab, 'W/m²', origine='mancante', nota='potenza o superficie non riportata')
    return fields + extra, cl


def build(urbem_dir, unitr_path, arch_path):
    unitr, tabula = read_unitr(unitr_path), read_tabula(arch_path)
    books = dict(_workbooks(urbem_dir))
    missing = [s for s in SHEETS if s not in books]
    if missing:
        raise SystemExit(f'ERRORE: schede URBEM non trovate in {urbem_dir}: {", ".join(missing)}')
    rows, per_sheet = [], {}
    for sheet in SHEETS:
        cands = proxy_candidates(sheet, books)
        pr = {p: books[p] for p in PROXY[sheet] if p in books}
        for ws in books[sheet]:
            head, fields = parse_sheet(ws)
            y0, y1 = years(ws.title)
            proxy_rows = []
            for pname, pwb in pr.items():          # proxy: the period of the other region containing y0
                for pws in pwb:
                    try:
                        a, b = years(pws.title)
                    except ValueError:
                        continue
                    if a <= max(y0, 1800) <= b:
                        proxy_rows.append((f'{pname} {pws.title}', parse_sheet(pws)[1]))
                        break
            allf, cl = integrate(sheet, ws.title, head, fields, unitr, tabula, proxy_rows, cands)
            for f in allf:
                f['origine_key'] = f['origine']
            per_sheet.setdefault(sheet, {})[ws.title] = (allf, cl)
            meta = dict(codice_archetipo=head.get('Archetype code'), scheda=sheet, regione=head.get('Region'),
                        zona=head.get('Climatic zone'), categoria=head.get('Building category'), periodo=ws.title,
                        anno_da=y0, anno_a=y1, n_APE=head.get('Number of records'))
            rows.append(dict(meta, sezione='HEADER', campo='Description', valore_testo=head.get('Description'), origine='URBEM'))
            rows.append(dict(meta, sezione='HEADER', campo='Classe C1-C5 (anno iniziale)', testo_integrato=cl,
                             origine='integrato', fonte='archetipi_ita.xlsx, foglio classi (stesse soglie in CLASSES)'))
            for f in allf:
                rows.append(dict(meta, **{k: v for k, v in f.items() if k not in ('row', 'label_ok', 'origine_key')}))
    return rows, per_sheet




# ----------------------------------------------------------------------------- English output (--lang en)
# Ordered phrase table applied to every generated text (longest phrases first); numbers are untouched.
EN = [
    ('tegole in laterizio, Q1 a 3 anni', 'clay tiles, Q1 after 3 years'), ('1 o 2 per camera', '1 or 2 per bedroom'),
    ('BDTRE (per unità)', 'BDTRE (per spatial unit)'), ('non usato da UWG', 'not used by UWG'),
    ('proxy zona E', 'zone-E proxy'), ('da decidere', 'to be decided'), ('mancante', 'missing'), ('integrato', 'integrated'),
    ('le caldaie di tipo non noto si assumono con la stessa ripartizione', 'boilers of unknown type are assumed to have the same split'),
    ('tra le caldaie di tipo noto, dalle schede di zona E', 'of the boilers of known type, from the zone-E scorecards'),
    ('quota di condensazione', 'share of condensing boilers'),
    ('maggioranza degli uffici di zona E senza impianto; uffici climatizzati come analisi di sensitività',
     'most zone-E offices have no cooling system; cooled offices as a sensitivity analysis'),
    ('residenziale: condizionatori sparsi non rappresentati', 'residential: scattered room air conditioners not represented'),
    ('potenze frigorifere URBEM quasi nulle', 'URBEM cooling powers close to zero'),
    ('zona E (schede con la voce "Absent"): impianto presente nel', 'zone E (scorecards reporting "Absent"): system present in'),
    ('degli APE con dato noto', 'of the EPCs with known data'), ('zona E: dato quasi sempre non noto, non utilizzabile', 'zone E: data almost always unknown, not usable'),
    ('raffrescamento assente nello scenario base (uffici climatizzati: sensitività, profilo UNI EN 16798-1 App. C)',
     'no cooling in the base scenario (cooled offices: sensitivity, UNI EN 16798-1 App. C profile)'),
    ('stesso ε usato per le resistenze superficiali della Tab. 7; coerente con le misure CRRC (tegole 0,86, lamiera 0,83, calcestruzzo 0,92)',
     'same ε used for the surface resistances of Table 7; consistent with CRRC measurements (clay tiles 0.86, metal sheet 0.83, concrete 0.92)'),
    ('→ codice delle schede condomini dello stesso periodo', '→ code of the apartment-block scorecards of the same period'),
    ('tipo prevalente URBEM', 'prevailing URBEM type'),
    ('nessuna descrizione URBEM: codice dalla tabella di diffusione Piemonte della UNI/TR 11552 (CIN05 fino al 1950, COP01 1930-1975, COP03 1976-2005) / codice delle schede condomini dello stesso periodo',
     'no URBEM description: code from the Piemonte diffusion table of UNI/TR 11552 (CIN05 until 1950, COP01 1930-1975, COP03 1976-2005) / code of the apartment-block scorecards of the same period'),
    ('nessuna descrizione URBEM: tipo di copertura diffuso nel periodo', 'no URBEM description: roof type common in the period'),
    ('URBEM rimanda ad A.8.3: il prospetto nazionale 22 (p. 31) è vuoto, valgono i valori predefiniti',
     'URBEM refers to A.8.3: national table 22 (p. 31) is empty, the default values apply'),
    ('UWG non ha il solaio a terra né i sottosistemi di emissione; ACS con lo stesso rendimento del riscaldamento',
     'UWG has no ground floor and no emission sub-systems; DHW uses the heating efficiency'),
    ('UWG non ha mesi: riscalda solo con canyon < 15 °C', 'UWG has no months: it heats only with canyon < 15 °C'),
    ('intonaci e laterizio: classe di colore ipotizzata', 'plaster and brick: assumed colour class'),
    ('classe di colore ipotizzata', 'assumed colour class'), ('parametro globale di UWG', 'global UWG parameter'),
    ('potenza o superficie non riportata', 'power or floor area not reported'),
    ('(progetto dei locali)', '(room design)'), ('persone per monolocale/bilocale', 'persons per studio/two-room flat'),
    ('per camera', 'per bedroom'), ('persone/m²', 'persons/m²'), ('(uffici piccoli)', '(small offices)'), ('(primaria)', '(primary)'),
    ('nota a)', 'note a)'),
    ('media armonica sui vettori URBEM', 'harmonic mean over the URBEM energy carriers'), ('autonomo', 'autonomous'), ('classe', 'class'),
    ('su PCS', 'on GCV'), ("non residenziale: centrale termica dell'edificio (prosp. 27)", 'non-residential: building central plant (table 27)'),
    ("URBEM (Guidelines par. 4) lascia il rendimento all'operatore", 'URBEM (Guidelines par. 4) leaves the efficiency to the modeller'),
    ('media pesata sul numero di APE dei periodi sovrapposti', 'mean weighted on the number of EPCs of the overlapping periods'),
    ('quote pesate sul numero di APE', 'shares weighted on the number of EPCs'), ('n pesato', 'weighted n'),
    ('nessuna scheda per il periodo: esteso ai periodi entro', 'no scorecard for the period: extended to periods within'),
    ('esteso ai periodi entro', 'extended to periods within'), ('anni', 'years'),
    ('mediana della potenza / mediana della superficie netta', 'median power / median net floor area'),
    ('potenza massima; profilo orario nella stessa pagina', 'maximum power; hourly profile on the same page'),
    ('somma delle potenze dei locali di un alloggio tipo / superficie', 'sum of the room powers of a typical dwelling / floor area'),
    ('densità media di edificio per il calcolo energetico', 'building-average density for energy calculation'), ('m² per persona', 'm² per person'),
    ('l per allievo × allievi/m²', 'l per pupil × pupils/m²'), ('con Su = mediana URBEM', 'with Su = URBEM median'),
    ('tetto a falda in coppi', 'pitched roof with clay tiles'), ('copertura piana in guaina bituminosa', 'flat roof with bituminous membrane'),
    ('valore massimo di legge (senza tolleranza)', 'legal maximum (without tolerance)'),
    ('vetro singolo fino al 1975, doppio 1976-2005, basso emissivo dal 2006', 'single glazing until 1975, double 1976-2005, low-e from 2006'),
    ('macchina frigorifera elettrica, efficienza media stagionale', 'electric chiller, seasonal mean efficiency'),
    ('categoria II, edificio a bassa emissione', 'category II, low-polluting building'), ('categoria II', 'category II'),
    ('geometria dal database edifici per ogni unità spaziale', 'geometry from the building database for each spatial unit'),
    ('codice UNI/TR 11552 citato nella descrizione (il primo è il prevalente)', 'UNI/TR 11552 code cited in the description (the first is the prevailing one)'),
    ('livello di isolamento secondo URBEM Annex 2', 'insulation level according to URBEM Annex 2'),
    ('la più vicina a TABULA id', 'closest to TABULA id'), ('sotto il campo della scheda', 'below the range of the structure'),
    ('oltre il campo della scheda', 'above the range of the structure'), ('variante con U massima', 'variant with maximum U'),
    ('con isolante', 'with insulation'), ('per la U TABULA id', 'for the TABULA U, id'), ('+ isolante', '+ insulation'),
    ('variante', 'variant'), ('U norma', 'U standard'), ('codice', 'code'),
    (': basso', ': low'), (': medio', ': medium'), (': alto', ': high'),
    ('14 h/giorno tra le 5 e le 23; 15/10-15/4', '14 h/day between 5 and 23 h; 15 Oct-15 Apr'), ('latente', 'latent'),
    ('assente', 'absent'), ('presente', 'present'),
    ('caldaia (tipo non noto)', 'boiler (unknown type)'), ('caldaia a condensazione', 'condensing boiler'),
    ('caldaia tradizionale', 'traditional boiler'), ('pompa di calore', 'heat pump'), ('teleriscaldamento', 'district heating'),
    ('camino / stufa', 'fireplace / stove'), ('non noto', 'unknown'),
    ('URBEM, zona E: regioni confinanti (VAL, LIG, LOM)', 'URBEM, zone E: bordering regions (VAL, LIG, LOM)'),
    ('URBEM, zona E: regioni confinanti + Trentino', 'URBEM, zone E: bordering regions + Trentino'),
    ('URBEM, zona E: anche regioni lontane', 'URBEM, zone E: including distant regions'),
    ('URBEM zona E (regioni confinanti) e decisione', 'URBEM zone E (bordering regions) and decision'),
    ('URBEM Piemonte (questa scheda)', 'URBEM Piemonte (this scorecard)'), ('URBEM, descrizione della scheda', 'URBEM, scorecard description'),
    ('tabella di diffusione Piemonte', 'Piemonte diffusion table'), ('(zona E, Piemonte)', '(zone E, Piemonte)'),
    ('finestre W1-W7', 'windows W1-W7'), ('tegole in laterizio, Q1 a 3 anni', 'clay tiles, Q1 after 3 years'),
    ('(colore medio)', '(medium colour)'), ('(colore scuro)', '(dark colour)'), ('prospetto', 'table'), ('prosp.', 'table'),
    ('(uffici)', '(offices)'), ('(scuole)', '(schools)'), ('appartamento', 'apartment'), ('casa indipendente', 'detached house'),
    ('scuola', 'school'), ('ufficio', 'office'), ('App. naz.', 'NA'), ('par. 14.2', 'par. 14.2'), (' e B.19', ' and B.19'),
    ('C.3 e prospetti B.10-B.11', 'C.3 and tables B.10-B.11'), ('decisione di progetto', 'project decision'), ('diretto', 'direct'),
    ('foglio classi (stesse soglie in CLASSES)', 'sheet classi (same thresholds as CLASSES)'),
    ('peso', 'weight'), ('mediana', 'median'), ('c. ', 'para. '), ('lett.', 'letter'), (' art. ', ' art. '), (' e ', ' and '),
]


def to_en(text):
    if not isinstance(text, str):
        return text
    for it, en in EN:
        if ' ' in it or not it.isalpha():
            text = text.replace(it, en)
        else:                                   # single words: whole words only ("presente" inside "rappresentati")
            text = re.sub(rf'\b{re.escape(it)}\b', en, text)
    return text


TXT = {
    'it': dict(cols=('Origine', 'Fonte (integrazione)', 'Metodo / nota', 'Altre regioni zona E (proxy)'), legend='LEGENDA',
               cls='classe C1-C5 del periodo', val='Value', restored='etichetta ripristinata',
               orig_cell='contenuto originale della cella', urbem_val='valore URBEM originale', suffix='integrato'),
    'en': dict(cols=('Origin', 'Source (integration)', 'Method / note', 'Other zone-E regions (proxy)'), legend='LEGEND',
               cls='C1-C5 class of the period', val='Value', restored='label restored',
               orig_cell='original cell content', urbem_val='original URBEM value', suffix='integrated'),
}
LEGEND = {
    'it': None,
    'en': [('Integrated copy of the URBEM scorecard {sheet}', True),
           ('Same sheets, rows and columns as the URBEM file. URBEM values are not modified: cells with "-" or referring to a standard '
            'are filled and coloured; columns M-P give origin, source, method and the values of the other zone-E regions.', False),
           ('green = integrated (Piemonte data, TABULA IT referred to Piemonte, UNI/TR 11552, standards)', False),
           ('light blue = zone-E proxy (URBEM scorecards of the same climatic zone: bordering regions VAL, LIG, LOM first, then Trentino, '
            'then the others; mean weighted on the number of EPCs)', False),
           ('yellow = to be decided (no data, conventional value to be confirmed)', False),
           ('orange = missing (no integration)', False),
           ('The rows "INTEGRATION FOR UWG" at the bottom of each sheet hold the UWG inputs that the URBEM scorecard does not include.', False),
           ('Geometry: the "-" geometry fields are taken for each spatial unit from the BDTRE building database (column M).', False),
           ('Generated by scripts/build_urbem_integrato.py --lang en; methodology in docs/methodology_urbem_integrated_scorecards.md.', False)],
}


FILL = {'integrato': 'FFE2EFDA', 'proxy zona E': 'FFDDEBF7', 'da decidere': 'FFFFF2CC', 'mancante': 'FFFCE4D6'}
ORIG_COL = 13          # M: origin, N: source, O: method / note, P: candidate values of other zone-E regions


def write_xlsx(per_sheet, out_dir: Path, lang='it'):
    """Integrated copy of every URBEM workbook, same sheets, same rows and columns."""
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.comments import Comment
    out_dir.mkdir(parents=True, exist_ok=True)
    bold, small = Font(bold=True, size=9), Font(size=8)
    written = []
    for sheet, periods in per_sheet.items():
        wb = load_workbook(io.BytesIO(RAW[sheet]))
        for title, (fields, cl) in periods.items():
            ws = wb[title]
            T = TXT[lang]
            for hdr in (10, 51):
                for j, t in enumerate(T['cols']):
                    c = ws.cell(hdr, ORIG_COL + j, t); c.font = bold
            tdef = 7 if isinstance(ws.cell(26, 7).value, str) and '%' in str(ws.cell(26, 7).value) else 4
            for f in fields:
                r = f.get('row')
                if r is None:
                    continue
                main = r < 50
                vcol = 7 if main else 5
                lo, hi = (3, 12) if main else (3, 10)
                if not f.get('label_ok'):                     # template defect (OFF): label overwritten by the value
                    old = ws.cell(r, 2).value
                    ws.cell(r, 2).value = f['campo']
                    note = T['restored']
                    if isinstance(old, str) and old.strip() not in ('-', ''):
                        free = [c for c in ((tdef,) if f['simbolo'] is None else (vcol,)) if ws.cell(r, c).value in (None, '-', '')]
                        if free and f['valore_testo']:
                            ws.cell(r, free[0]).value = old
                        else:
                            note += f'; {T["orig_cell"]}: {old}'
                    ws.cell(r, 2).comment = Comment(note, 'integrazione')
                if f['simbolo'] is not None:                  # numeric row: values in the value column
                    tcol = vcol
                else:                                         # categorical row: where URBEM writes the text
                    used = [c for c in range(lo, hi) if ws.cell(r, c).value not in (None, '')]
                    tcol = used[0] if used else tdef
                o = f['origine_key']
                if o in FILL and (f['valore_integrato'] is not None or f['testo_integrato']):
                    c = ws.cell(r, vcol if f['valore_integrato'] is not None else tcol)
                    old = c.value
                    c.value = f['valore_integrato'] if f['valore_integrato'] is not None else (to_en(f['testo_integrato']) if lang == 'en' else f['testo_integrato'])
                    c.fill = PatternFill('solid', fgColor=FILL[o])
                    if old not in (None, '-', ''):
                        c.comment = Comment(f'{T["urbem_val"]}: {old}', 'integration')
                elif o in FILL:
                    ws.cell(r, vcol if f['simbolo'] is not None else tcol).fill = PatternFill('solid', fgColor=FILL[o])
                for j, k in enumerate(('origine', 'fonte', 'metodo', 'proxy')):
                    v = f.get(k)
                    if lang == 'en':
                        v = to_en(v)
                    if k == 'metodo' and f.get('nota'):
                        v = (v + ' — ' if v else '') + (to_en(f['nota']) if lang == 'en' else f['nota'])
                    if v:
                        x = ws.cell(r, ORIG_COL + j, v); x.font = small
            # section for UWG inputs, same columns as the main table
            r0 = ws.max_row + 2
            ws.cell(r0, 1, 'INTEGRATION FOR UWG').font = bold
            ws.cell(r0, 2, f'{T["cls"]}: {cl}').font = small
            for col, t in ((2, 'Data'), (4, 'Symbol'), (6, 'Unit of measure'), (7, T['val']),
                           (ORIG_COL, T['cols'][0]), (ORIG_COL + 1, T['cols'][1]), (ORIG_COL + 2, T['cols'][2])):
                ws.cell(r0 + 1, col, t).font = bold
            r = r0 + 2
            for f in fields:
                if f.get('row') is not None or f['sezione'] != 'INTEGRATION FOR UWG':
                    continue
                ws.cell(r, 2, f['campo']); ws.cell(r, 6, f['unita'])
                tr = to_en if lang == 'en' else (lambda x: x)
                v = f['valore_integrato'] if f['valore_integrato'] is not None else tr(f['testo_integrato'])
                c = ws.cell(r, 7, v)
                if f['origine_key'] in FILL:
                    c.fill = PatternFill('solid', fgColor=FILL[f['origine_key']])
                if f['testo_integrato'] and f['valore_integrato'] is not None:
                    ws.cell(r, 8, tr(f['testo_integrato']))
                ws.cell(r, ORIG_COL, tr(f['origine'])).font = small
                ws.cell(r, ORIG_COL + 1, tr(f['fonte'])).font = small
                ws.cell(r, ORIG_COL + 2, ' — '.join(tr(x) for x in (f['metodo'], f['nota']) if x)).font = small
                r += 1
        leg = wb.create_sheet(T['legend'], 0)
        lines = [(t.format(sheet=sheet), b) for t, b in LEGEND['en']] if lang == 'en' else [('Copia integrata della scheda URBEM ' + sheet, True),
                 ('Stessi fogli, righe e colonne del file URBEM. I valori URBEM non sono modificati: le celle con "-" o con il rimando a una norma '
                  'sono compilate e colorate; le colonne M-P riportano origine, fonte, metodo e i valori delle altre regioni della zona E.', False),
                 ('verde = integrato (dati del Piemonte, TABULA IT riferita al Piemonte, UNI/TR 11552, norme)', False),
                 ('azzurro = proxy zona E (dato delle schede URBEM della stessa zona climatica: prima le regioni confinanti VAL, LIG, LOM, poi il Trentino, poi le altre; media pesata sul numero di APE)', False),
                 ('giallo = da decidere (nessun dato, valore convenzionale da confermare)', False),
                 ('arancio = mancante (nessuna integrazione)', False),
                 ('Le righe "INTEGRATION FOR UWG" in fondo a ogni foglio contengono i dati richiesti da UWG che la scheda URBEM non prevede.', False),
                 ('Geometria: i campi "-" della geometria si ricavano per ogni unità spaziale dal BDTRE (colonna M).', False),
                 ('Generato da scripts/build_urbem_integrato.py; fonti: UNI/TR 11552:2014, TABULA IT (zona E, Piemonte), UNI EN 16798-1:2019, '
                  'CEN/TR 16798-2:2019, UNI EN 15193-1:2021, UNI/TS 11300-1:2014, UNI/TS 11300-2:2019, DM 26/06/2015, DPR 74/2013, CRRC.', False)]
        for i, (t, b) in enumerate(lines, 1):
            leg.cell(i, 1, t).font = Font(bold=b, size=10)
        for k, col in ((3, 'FFE2EFDA'), (4, 'FFDDEBF7'), (5, 'FFFFF2CC'), (6, 'FFFCE4D6')):
            leg.cell(k, 2).fill = PatternFill('solid', fgColor=col)
        leg.column_dimensions['A'].width = 150
        path = out_dir / f'{sheet}_{T["suffix"]}.xlsx'
        wb.save(path)
        written.append(path)
    return written


COLS_EN = ['archetype_code', 'scorecard', 'region', 'zone', 'category', 'period', 'year_from', 'year_to', 'n_EPC',
           'section', 'field', 'symbol', 'unit', 'mean', 'std_dev', 'Q1', 'median', 'Q3', 'text_value',
           'origin', 'integrated_value', 'integrated_text', 'source', 'method', 'note', 'proxy']


def write_csv(rows, out, lang='it'):
    out.parent.mkdir(parents=True, exist_ok=True)
    if lang == 'en':     # international CSV: "," separator, "." decimals
        fmt = lambda v: ('' if v is None else (f'{v:.6g}' if isinstance(v, float) else to_en(str(v))))
        delim, header = ',', COLS_EN
    else:
        fmt = lambda v: ('' if v is None else (f'{v:.6g}'.replace('.', ',') if isinstance(v, float) else str(v)))
        delim, header = ';', COLS
    with open(out, 'w', newline='', encoding='utf-8-sig') as fh:
        w = csv.writer(fh, delimiter=delim)
        w.writerow(header)
        for r in rows:
            w.writerow([fmt(r.get(c)) for c in COLS])


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--urbem-dir', type=Path, default=URBEM_DIR)
    ap.add_argument('--unitr', type=Path, default=UNITR)
    ap.add_argument('--archetipi', type=Path, default=ARCH)
    ap.add_argument('--out', type=Path, default=OUT, help='CSV in formato lungo (stesso contenuto)')
    ap.add_argument('--out-xlsx', type=Path, default=None, help='cartella delle schede integrate')
    ap.add_argument('--lang', choices=('it', 'en'), default='it', help='lingua dei testi di integrazione (it/en)')
    a = ap.parse_args()
    if a.lang == 'en':
        out_xlsx = a.out_xlsx or ROOT / 'data' / 'archetypes' / 'urbem_integrated_en'
        out_csv = a.out if a.out != OUT else ROOT / 'data' / 'archetypes' / 'urbem_integrated_en.csv'
    else:
        out_xlsx, out_csv = a.out_xlsx or OUT_XLSX, a.out
    rows, per_sheet = build(a.urbem_dir, a.unitr, a.archetipi)
    for p in write_xlsx(per_sheet, out_xlsx, a.lang):
        print(f'scritto {p}')
    write_csv(rows, out_csv, a.lang)
    a.out = out_csv
    from collections import Counter
    c = Counter(r['origine'] for r in rows)
    print(f'{len(rows)} righe scritte in {a.out}')
    print('  ' + ', '.join(f'{k}: {v}' for k, v in c.most_common()))


if __name__ == '__main__':
    main()
