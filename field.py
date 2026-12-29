# Modifications Copyright 2026 Omar Mohamed
# farrz-ple: integrate R2 DOCX and CSV checks with native archive and register auditing.
"""Small task-side probes. Runs under the workspace Python, never on the model server."""
import ast
import csv
import fnmatch
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from xml.etree import ElementTree as ET
from zipfile import ZipFile


EXCEL_ERRORS = {"#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#N/A", "#NUM!", "#NULL!"}
# Only unambiguously unfinished template placeholders trigger hard errors;
# never match mathematical inequalities such as "Bi << 0.1 and Fo >> 0.2".
HARD_PLACEHOLDER_RE = re.compile(
    r"(\[(?i:TODO|TBD|INSERT[^\]]*|FILL[^\]]*|PLACEHOLDER[^\]]*|YOUR[^\]]*|"
    r"SELECT\s+[^\]]*|DELETE\s+[^\]]*|CHOOSE\s+[^\]]*|ENTER\s+[^\]]*|"
    r"SPECIFY\s+[^\]]*|REPLACE\s+[^\]]*|_+)\]|"
    r"<<[A-Z][A-Z0-9_ -]{1,38}>>|\b(?:TODO|FIXME)\b)"
)
SOFT_PLACEHOLDER_RE = re.compile(r"\bTBD\b")


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1048576), b""):
            h.update(chunk)
    return h.hexdigest()


def inventory(spec):
    start = {}
    for name in spec['paths']:
        path = Path(name)
        for p in path.rglob('*') if path.is_dir() else [path]:
            if p.is_file():
                start[str(p.absolute())] = digest(p)
    counts, samples, revisions = Counter(), [], []
    sample_bytes=0
    for base, dirs, files in os.walk('.'):
        dirs[:] = sorted(d for d in dirs if not d.startswith('.') and d not in ('node_modules','__pycache__'))
        for file in sorted(files):
            p = Path(base, file)
            counts[p.suffix.lower()] += 1
            # Late-declared files: keep metadata locally, never stream/hash the entire source tree.
            try:
                stat = p.stat()
            except OSError:
                continue
            start.setdefault(str(p.absolute()), [stat.st_size, stat.st_mtime_ns])
            if len(samples)<150 and sample_bytes<16000:
                size=stat.st_size
                samples.append([str(p),size])
                sample_bytes+=len(json.dumps(samples[-1]))
            if len(revisions)<40 and re.search(
                    r'rev[._ -]?\w|amend|supersed|transmittal|addend|replac|issued|rfi|template|'
                    r'errata|markup|basis|draft|latest|final|update|comment',str(p),re.I):
                revisions.append(str(p))
        if sum(counts.values())>10000:
            start['incomplete']=True
            break
    from importlib.util import find_spec
    libraries = 'fitz PIL ifcopenshell ezdxf openpyxl scipy shapely numpy docx pypdf pdfplumber pandas sympy pint'.split()
    return dict(start=start, types=counts.most_common(20), paths_and_bytes=samples, unlisted=sum(counts.values())-len(samples), version_leads=revisions,
                commands=[k for k in ('pdfinfo','pdftoppm','pdftotext','tesseract','libreoffice','gs','soffice','unzip') if shutil.which(k)],
                installed=[m for m in libraries if find_spec(m)], outputs=spec['paths'])


def reject_duplicate(items):
    d = dict(items)
    if len(d)!=len(items):
        raise ValueError('duplicate JSON key')
    return d


def compare(left, right, identity, fields):
    keys, cols = identity.split(','), fields.split(',')
    def records(file):
        path, _, member = file.partition('!')
        if member:
            with ZipFile(path) as z:
                raw=z.read(member)
        else:
            raw=Path(path).read_bytes()
        reader=csv.DictReader(io.StringIO(raw.decode('utf-8-sig')),strict=True)
        if not reader.fieldnames or len(set(reader.fieldnames))!=len(reader.fieldnames):
            raise ValueError('empty or ambiguous header in '+file)
        result={}
        for row in reader:
            k=tuple(row[c].strip() for c in keys)
            if not all(k) or k in result:
                raise ValueError(f'{file} check identity {k} at row {reader.line_num}')
            result[k]=tuple(row[c].strip() for c in cols)
        if not result:
            raise ValueError('no records in '+file)
        return result
    a,b=records(left),records(right)
    mismatch=[(k,v,b.get(k)) for k,v in a.items() if b.get(k)!=v]
    extra=sorted(b.keys()-a.keys())
    return dict(frozen_columns=cols,expected=len(a),actual=len(b),missing_or_changed=len(mismatch),
                extra=len(extra),sample=mismatch[:8],unexpected=extra[:8])


def register(rows, label, errors, notes):
    # Find the header even below a project title block.
    for num,row in enumerate(rows,1):
        cols = [re.sub('[^a-z]+','_',str(v or '').lower()).strip('_') for v in row]
        src = next((i for i,v in enumerate(cols) if v in ('document','governing_document','source','source_document','doc')),None)
        sec = next((i for i,v in enumerate(cols) if v in ('clause','section','reference','clause_section','clause_or_section')),None)
        if src is not None and sec is not None:
            break
    else:
        if 'register' in label.lower():
            notes.append(label+' verify source and clause columns manually')
        return
    val = next((cols.index(v) for v in ('value','limit','parameter_value','requirement') if v in cols),None)
    unit = cols.index('unit') if 'unit' in cols else None
    flags, faults = defaultdict(list), defaultdict(list)
    binding = bool(re.search(r'(?i)register|constraint|compliance',label) or 'parameter' in cols and 'value' in cols)
    mandatory = faults if binding else flags
    used = set()
    count = 0
    for n,row in enumerate(rows,num+1):
        def field(i):
            return str(row[i]).strip() if i is not None and i<len(row) and row[i] is not None else ''
        doc,ref,limit = map(field,(src,sec,val))
        if not any(str(x or '').strip() for x in row):
            continue
        count+=1
        used.add(doc.casefold())
        if not doc or not ref:
            mandatory['missing source or section'].append(n)
        if re.search(r'\b(superseded|obsolete|void|draft only)\b',doc,re.I):
            mandatory['inactive reference, verify governing revision'].append(n)
        if re.search(r'\.(pdf|xlsx?|docx?|dxf|csv)\b',doc,re.I):
            flags['check cited document identity and revision against source title'].append(n)
        if re.fullmatch(r'(?i)(row\s*\d+|cell\s*\w+|[a-z]{1,3}\d+)',ref):
            flags['identify governing requirement behind cell address'].append(n)
        if unit is not None and re.search(r'\d',limit) and not field(unit):
            flags['check numeric units'].append(n)
        clean=re.sub(r'\([^)]*\)','',ref)
        ids=set(re.findall(r'\b[A-Z]{1,8}-\d{2,}\b',doc))
        if re.search(r'\S\s*;\s*\S',doc) or len(ids)>1 and re.search(r'[,/&]|\band\b',doc):
            mandatory['multiple source documents, split citations'].append(n)
        if re.search(r'(?i)\S\s*;\s*\S|\d+\.\d+\s*(?:and|,|&)\s*\d+\.\d+|\b(section|clause|table|article|figure)\s+\d.*\b\1\s+\d',clean):
            mandatory['multiple clauses, split independent limits'].append(n)
        if re.search(r'\d[^;]*;[^;]*\d',limit):
            pieces=limit.split(';')
            values=sum(bool(re.search(r'(?<![\w-])\d+(?:\.\d+)?\s*(?:%|mm|m|kpa|kn|ft|kw|s|v|a)(?!\w)',part,re.I)) for part in pieces)
            group=mandatory if values>1 else flags
            group['check combined numerical limits and units'].append(n)
        elif len(re.findall(r'\d+(?:\.\d+)?',limit))>=3:
            flags['check range versus independent constraints'].append(n)
        if re.search(r'\b(load|spacing|voltage|capacity|pressure|thickness|maximum|minimum)\b',limit,re.I) and not re.search(r'\d',limit):
            flags['confirm omitted numerical value'].append(n)
    if binding and not count:
        errors.append(label+' empty requirement register')
    if binding and count:
        # Only a source coverage lead. A drawing can be informative or superseded.
        tokens=lambda s:set(re.findall(r'[a-z0-9]{3,}',s.lower()))
        cited=tokens(' '.join(used))
        leads=[p.name for p in Path('.').glob('**/*') if p.suffix.lower() in {'.pdf','.docx','.xlsx','.dxf'}
               and tokens(p.stem) and not tokens(p.stem)&cited and 'output' not in p.parts]
        if leads:
            notes.append(f'{label} compare input titles against citations {sorted(leads)[:6]}')
    for target,group in [(errors,faults),(notes,flags)]:
        for reason,indices in group.items():
            target.append(f'{label} {reason} at rows {indices[:6]} ({len(indices)} total)')


def decision_basis(text):
    """A review lead only. A match is never proof of a defect."""
    for pattern, question in (
        (r'signatures? (?:required|missing|verified|on file)|(?:signed|unsigned) (?:by|and|record|form|certificate)|'
         r'(?:is|was|are|were) (?:not )?signed|(?:signed|unsigned)\s*[,;]\s*[\w.-]+ (?:signed|unsigned|open|pending)',
         'Check each claimed signature against the current record, signatory, date and covered object.'),
        (r'authori[sz]ation|signed approval|sign.off|permission to|energiz\w*|release (?:for|to)|approved for',
         'Does current authorization cover this object, action and date?'),
        (r'available capacity|required capacity|capacity (?:shortfall|margin)|shortfall|overload\w*|exceed\w* (?:the )?limit',
         'Rebuild peak demand and available capacity under the controlling conditions.'),
        (r'validat(?:ed|ion)|convergen\w*|acceptance|fit for|noncompliant|not compliant|reject(?:ed)?|disposition',
         'Does the test or calculation actually support the stated disposition and scope?'),
        (r'(?:missing|pending|unsigned|unverified|conflicting) (?:approval|evidence|records?|data)|(?:approval|signatures?) (?:pending|missing)',
         'Check whether missing evidence changes the conclusion.'),
    ):
        if re.search(r'\b(?:'+pattern+r')\b',text,re.I):
            return question
    return ''


def office(path, label, errors, notes):
    with ZipFile(path) as z:
        if z.testzip():
            raise ValueError('failed Office CRC')
        if path.suffix.lower()=='.docx':
            if "word/document.xml" not in z.namelist():
                errors.append(f"{label}: invalid docx (missing word/document.xml)")
                return
            paras = []
            for nm in z.namelist():
                if nm == "word/document.xml" or (
                    (nm.startswith("word/header") or nm.startswith("word/footer"))
                    and nm.endswith(".xml")
                ):
                    root = ET.fromstring(z.read(nm))
                    for p_el in root.iter():
                        if p_el.tag.endswith("}p"):
                            txt = "".join(t.text for t in p_el.iter() if t.tag.endswith("}t") and t.text)
                            if txt.strip():
                                paras.append(txt)
            full = "\n".join(paras).strip()
            if len(full) < 20:
                errors.append(f"{label}: docx appears nearly empty ({len(full)} chars)")
                return
            hits = HARD_PLACEHOLDER_RE.findall(full)
            if hits:
                uniq = sorted(set(h.strip() for h in hits))[:6]
                errors.append(f"{label}: unresolved placeholder text found ({', '.join(uniq)})")
            elif SOFT_PLACEHOLDER_RE.search(full):
                notes.append(
                    f"{label}: contains 'TBD' — verify it is quoted from source records, not an unfinished entry"
                )
            elif re.search(r"\{\{[^{}]+\}\}", full):
                notes.append(label+' check unresolved placeholders')
            return decision_basis(full)
        titles = [s.get('name') for s in ET.fromstring(z.read('xl/workbook.xml')).findall('.//{*}sheet')]
        if not titles:
            errors.append(label+' workbook contains no sheets')
        shared=[]
        if 'xl/sharedStrings.xml' in z.namelist():
            shared=[''.join(s.itertext()) for s in ET.fromstring(z.read('xl/sharedStrings.xml'))]
        for name in z.namelist():
            if re.fullmatch(r'xl/worksheets/sheet\d+\.xml',name):
                cached = 0
                def rows(sheet):
                    nonlocal cached
                    for _,row in ET.iterparse(sheet):
                        if not row.tag.endswith('}row'):
                            continue
                        values=[]
                        for cell in row.findall('{*}c'):
                            col=0
                            for letter in re.match('[A-Z]+',cell.get('r'))[0]:
                                col=26*col+ord(letter)-64
                            value=cell.findtext('{*}v') or ''
                            if cell.get('t')=='s':
                                value=shared[int(value)]
                            if cell.get('t')=='inlineStr':
                                value=''.join(cell.itertext())
                            if cell.get('t')=='e':
                                errors.append(f'{label} {name} error cell {cell.get("r")}')
                            if cell.find('{*}f') is not None and not value:
                                cached+=1
                            values.extend(['']*(col-len(values)-1))
                            values.append(value)
                        row.clear()
                        yield values
                with z.open(name) as sheet:
                    index=int(re.search(r'(\d+)\.xml',name)[1])-1
                    title=titles[index] if index<len(titles) else name
                    register(rows(sheet),label+'/'+title,errors,notes)
                if cached:
                    issues=errors if shutil.which('soffice') or shutil.which('libreoffice') else notes
                    issues.append(f'{label} {name} has {cached} formulas without cached values, recalculate and verify')


def ifc(path, label, errors, notes, routes=None, penetration=None):
    try:
        import ifcopenshell as lib
    except ImportError:
        if routes is not None or path.stat().st_size>32*1024**2:
            raise
        text=re.sub(r"'(?:''|[^'])*'|/\*.*?\*/","",path.read_text('latin1'),flags=re.S).upper()
        ids=re.findall(r'#(\d+)\s*=',text)
        dangling=set(re.findall(r'#(\d+)',text))-set(ids)
        if not ids or len(ids)!=len(set(ids)) or dangling or 'END-ISO-10303-21;' not in text:
            errors.append(f'{label} incomplete STEP, duplicate identifiers or unresolved references {sorted(dangling)[:5]}')
        types=Counter(re.findall(r'=\s*(IFC\w+)\s*\(',text))
        notes.append(f'{label} STEP only, {len(ids)} records, {types.most_common(6)}. Geometry and schema unverified.')
        return
    import ifcopenshell.geom as geom
    import ifcopenshell.validate as validate
    m = lib.open(str(path))
    for cls in ['IfcProject','IfcProduct','IfcUnitAssignment','IfcShapeRepresentation']:
        if not m.by_type(cls):
            errors.append(label+' missing '+cls)
    log = validate.json_logger()
    validate.validate(m,log,express_rules=True)
    violations = [x for x in log.statements if x['level']=='error']
    if violations:
        errors.append(f'{label} {len(violations)} schema/EXPRESS findings: '+str(violations[0]['message'])[:200])
    runs = [e for e in m.by_type('IfcFlowSegment') if e.Representation]
    fittings = [e for e in m.by_type('IfcFlowFitting') if e.Representation]
    if not runs:
        if routes is not None:
            errors.append(label+' no segments for routing checks')
        return
    # Build a triangle BVH from represented products. Test penetration separately from contact.
    solids = [e for e in m.by_type('IfcElement') if e.Representation and not
              (e.is_a('IfcFlowSegment') or e.is_a('IfcFeatureElement') or e.is_a('IfcFlowFitting'))]
    index = geom.tree()
    it = geom.iterator(geom.settings(),m,1,include=runs+solids+fittings)
    seen=set()
    if not it.initialize():
        errors.append(label+' no geometry could be meshed')
        return
    while True:
        shape=it.get()
        index.add_element(shape)
        seen.add(shape.id)
        if not it.next():
            break
    def name(e):
        return e.Name or e.GlobalId
    missing=[name(e) for e in runs+solids+fittings if e.id() not in seen]
    if missing:
        notes.append(f'{label} unmeshed objects {missing[:8]}')
    def pairs(hits):
        return {tuple(sorted([hit.a.id(),hit.b.id()])) for hit in hits}
    def examples(ids):
        return ', '.join(name(m[i])+' / '+name(m[j]) for i,j in sorted(ids)[:8])
    near=set()
    for other in [runs,solids]:
        if not other:
            continue
        clash = pairs(index.clash_intersection_many(runs,other,tolerance=penetration or 0.,check_all=True))
        touch = pairs(index.clash_collision_many(runs,other,allow_touching=True))
        if clash:
            report=notes if penetration is None else errors
            report.append(f'{label} mesh penetration ({len(clash)}), limit in m {penetration}: '+examples(clash))
        # On compound solids the two BVH traversals can disagree at a joint.
        # Recheck unresolved contacts when the brief gives an overlap tolerance.
        if penetration is not None and touch-clash:
            extra=pairs(index.clash_intersection_many(runs,other,tolerance=penetration,check_all=False))-clash
            if extra:
                # A flush, non-overlapping face can also trip this traversal.
                notes.append(f'{label} mesh penetration risk, BVH modes disagree at {penetration} m: '
                             +examples(extra)+'. Recheck in both modes. Prefer positive clearance within '
                             'joint tolerances. A shared face can flag even without physical overlap.')
                clash |= extra
        if touch-clash:
            notes.append(f'{label} contact or junction ({len(touch-clash)}), compare permitted interfaces: '+examples(touch-clash))
        near |= touch
    # Exact source and demand IDs come from the engineer's source takeoff, never from grader data.
    if routes is not None:
        if not routes.get('services') or not all(s.get('targets') for s in routes['services']):
            raise ValueError('specify nonempty service and demand sets')
        candidates=runs+solids+fittings
        gap=float(routes.get('gap_m',0.001))
        if not math.isfinite(gap) or gap<0:
            raise ValueError('invalid permitted gap')
        near |= pairs(index.clash_collision_many(runs+fittings,candidates,allow_touching=True))
        if gap:
            near |= pairs(index.clash_clearance_many(runs+fittings,candidates,clearance=gap))
        edges=defaultdict(set)
        for i,j in near:
            edges[i].add(j)
            edges[j].add(i)
        for req in routes['services']:
            def lookup(token):
                ids=[e.id() for e in candidates if token in (e.GlobalId,e.Name)]
                if len(ids)!=1:
                    raise ValueError(f'absent or ambiguous service object {token}')
                return ids[0]
            allowed=set(map(lookup,req['via']))
            start=lookup(req['source'])
            reached={start}
            stack=[start]
            while stack:
                for nxt in edges[stack.pop()]-reached:
                    reached.add(nxt)
                    if nxt in allowed:
                        stack.append(nxt)
            for end in req['targets']:
                if lookup(end) not in reached:
                    errors.append(f'{label} {req["source"]} cannot reach {end}')
    else:
        # Broad proximity is a search radius, not a joint tolerance or a pass criterion.
        network=[e for e in runs+fittings if e.id() in seen]
        ends=[e for e in solids if e.id() in seen and (e.is_a('IfcFlowTerminal') or
              (e.is_a('IfcBuildingElementProxy') and re.search(
               r'(?:tap|drop|termin(?:al|ation)?|branch|riser|stub|outlet|inlet|feed|source)(?![a-z])',
               f'{e.Name or ""} {e.ObjectType or ""}',re.I)))]
        if not network:
            return
        neighbors=defaultdict(set)
        nearby=pairs(index.clash_collision_many(network,network+ends,allow_touching=True))
        nearby.update(pairs(index.clash_clearance_many(network,network+ends,clearance=.25)))
        for i,j in nearby:
            neighbors[i].add(j)
            neighbors[j].add(i)
        systems=defaultdict(set)
        for group in m.by_type('IfcSystem'):
            for rel in m.get_inverse(group):
                if not rel.is_a('IfcRelAssignsToGroup'):
                    continue
                for member in rel.RelatedObjects:
                    systems[member.id()].add(group.id())
        def buckets(e):
            if systems[e.id()]:
                return systems[e.id()]
            tag=re.match(r'([A-Za-z][A-Za-z0-9]*)[-_ /]',e.Name or '')
            return {tag[1].upper() if tag else e.is_a()}
        services=defaultdict(set)
        for item in network:
            for key in buckets(item):
                services[key].add(item.id())
        # Background terminals can be obstacles without being route demands.
        linked={e for e in ends if e.is_a('IfcBuildingElementProxy') or buckets(e).intersection(services)}
        unassigned=Counter(e.is_a() for e in ends if e not in linked)
        split=[]
        for key,members in services.items():
            remaining=members.copy()
            parts=[]
            while remaining:
                queue=[remaining.pop()]
                for i in queue:
                    added=neighbors[i]&remaining
                    remaining-=added
                    queue.extend(added)
                parts.append((len(queue),name(m[queue[0]])))
            if len(parts)>1:
                split.append((name(m[key]) if isinstance(key,int) else key,len(parts),sorted(parts)[:3]))
        detached=[name(e) for e in ends if e in linked and not any(
                  not systems[e.id()] or not systems[n] or systems[e.id()]&systems[n]
                  for n in neighbors[e.id()])]
        notes.append(f'{label} {len(runs)} segments, {len(services)} system or inferred groups. '
                     f'Proximity screen at 250 mm: split groups {len(split)} {split[:5]}, '
                     f'detached endpoint candidates {len(detached)}/{len(linked)} {detached[:8]}. '
                     f'Terminals without matching service (check scope): {dict(unassigned)}. '
                     'Proximity cannot prove service. Verify source, allowed relays and all demands from originals with ple route and a map.')


def inspect_file(p, label, errors, notes, package=None, penetration=None):
    ext = p.suffix.lower()
    if not p.stat().st_size:
        errors.append(label+' empty')
        return
    if ext=='.zip':
        with ZipFile(p) as z, tempfile.TemporaryDirectory() as tmp:
            members={i.filename:i for i in z.infolist() if not i.is_dir()}
            if not members or len(members)!=len([i for i in z.infolist() if not i.is_dir()]):
                errors.append(label+' empty package or duplicate names')
            if z.testzip():
                errors.append(label+' bad CRC')
            if package:
                for group in package['groups']:
                    if not any(v.file_size and fnmatch.fnmatchcase(n.removeprefix(package['prefix']),pat)
                               for n,v in members.items() for pat in group):
                        errors.append(label+' missing '+' or '.join(group))
            for i,(n,v) in enumerate(members.items()):
                if not v.file_size or n.endswith('/'):
                    continue
                child=Path(tmp,str(i)+Path(n).suffix)
                if child.suffix.lower()=='.zip' or v.file_size>64*1024**2:
                    notes.append(n+' member not deeply inspected')
                    continue
                child.write_bytes(z.read(v))
                check_one(child,n,errors,notes,penetration=penetration)
    elif ext in ('.xlsx','.docx','.xlsm'):
        return office(p,label,errors,notes)
    elif ext in ('.txt','.md'):
        with p.open(encoding='utf-8',errors='replace') as src:
            return decision_basis(src.read(64000))
    elif ext=='.json':
        def finite(v):
            if not math.isfinite(float(v)):
                raise ValueError('non-finite number')
            return float(v)
        json.loads(p.read_bytes(),object_pairs_hook=reject_duplicate,parse_constant=finite,parse_float=finite)
    elif ext=='.csv':
        with p.open(encoding='utf-8-sig',newline='') as src:
            rows = []
            bad_cells = []
            for row in csv.reader(src, strict=True):
                if not any(c.strip() for c in row):
                    continue
                first = row[0].strip().upper()
                if first.startswith("#") and first not in EXCEL_ERRORS:
                    continue
                rows.append(row)
                if len(bad_cells) < 5:
                    for c_i, val in enumerate(row, 1):
                        s = val.strip()
                        if s.upper() in EXCEL_ERRORS or s.lower() in ("nan", "inf", "+inf", "-inf"):
                            bad_cells.append(f"R{len(rows)}C{c_i}={s}")
                            if len(bad_cells) >= 5:
                                break
        if bad_cells:
            errors.append(f"{label}: invalid CSV values ({', '.join(bad_cells)})")
        if not rows or any(len(x)!=len(rows[0]) for x in rows):
            errors.append(label+' missing or ragged CSV')
        else:
            if len(rows) == 1:
                notes.append(f"{label}: CSV has header only (0 data rows)")
            if len(set(rows[0]))<len(rows[0]):
                notes.append(label+' repeated headers, check column identities')
            register(iter(rows),label,errors,notes)
    elif ext=='.py':
        mod=ast.parse(p.read_bytes())
        if any(isinstance(n,ast.Raise) and 'NotImplementedError' in ast.unparse(n) for n in ast.walk(mod)):
            errors.append(label+' unimplemented Python branch')
        if any(isinstance(n,ast.Call) and ast.unparse(n.func).endswith(('guid.new','uuid4')) for n in ast.walk(mod)):
            notes.append(label+' generated identifiers may change on replay')
    elif ext=='.ifc':
        if b'ISO-10303-21;' not in p.open('rb').read(256):
            raise ValueError('invalid STEP header')
        ifc(p,label,errors,notes,penetration=penetration)
    elif ext=='.dxf':
        import ezdxf
        drawing=ezdxf.readfile(p)
        audit=drawing.audit()
        if audit.errors or not len(drawing.modelspace()):
            errors.append(label+' DXF audit or empty modelspace')
        if audit.fixes:
            notes.append(label+' DXF reader applied fixes in memory')
    elif ext=='.pdf':
        if p.read_bytes()[:5]!=b'%PDF-':
            raise ValueError('invalid PDF header')
        try:
            import fitz
        except ImportError:
            if not shutil.which('pdfinfo'):
                raise
            subprocess.run(['pdfinfo',str(p.resolve())],capture_output=True,timeout=20,check=True)
            return
        with fitz.open(p) as doc:
            if not len(doc):
                errors.append(label+' PDF has no pages')
            elif not any(page.get_text().strip() for page in doc):
                notes.append(label+' verify image-only PDF visually')


def check_one(p,label,errors,notes,package=None,penetration=None):
    try:
        return inspect_file(p,label,errors,notes,package,penetration)
    except ImportError as exc:
        notes.append(f'{label} limited inspection ({exc})')
    except Exception as exc:
        errors.append(f'{label} {type(exc).__name__}: {str(exc)[:200]}')


def audit(spec, extra, baseline, checks=(), run=None):
    errors,notes,ids=[],[],{}
    focus=''
    rebuilt=None
    targets={os.path.abspath(path):path for path in extra}
    targets.update({os.path.abspath(path):path for path in spec['paths']})
    for name in targets.values():
        item=Path(name)
        if not item.exists():
            errors.append('missing '+name)
            continue
        members=sorted(p for p in item.rglob('*') if p.is_file()) if item.is_dir() else [item]
        unchanged=True
        for p in members:
            key=os.path.abspath(p)
            if str(p) not in ids:
                ids[str(p)]=digest(p)
                lead=check_one(p,str(p),errors,notes,spec['packages'].get(name),spec.get('penetration_m'))
                focus=focus or lead or ''
            old=baseline.get(key)
            if isinstance(old,list):
                stat=p.stat()
                if old==[stat.st_size,stat.st_mtime_ns]:
                    notes.append(f'{p}: appears unchanged since inventory; confirm this is a final output')
            elif old is None and baseline.get('incomplete'):
                notes.append(f'{p}: initial state unknown')
            if ids[str(p)]!=old:
                unchanged=False
        if not members or unchanged:
            errors.append(name+' empty or unchanged from initial state')
    program=spec['replay']
    if program and program in ids and not errors:
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp,'result.ifc')
            (out.parent/'output').mkdir()
            try:
                proc=subprocess.run([sys.executable,str(Path(program).resolve()),str(out)],
                    cwd=tmp,timeout=60,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
                if proc.returncode or not out.is_file() or not out.stat().st_size:
                    errors.append('generator failed to produce requested file '+proc.stderr[-300:].decode(errors='replace'))
                else:
                    check_one(out,'replay.ifc',errors,notes,penetration=spec.get('penetration_m'))
                    rebuilt=digest(out)
                    if spec['model'] and Path(spec['model']).is_file() and digest(Path(spec['model']))!=rebuilt:
                        notes.append('Saved and rebuilt IFC differ. Check geometry and nondeterministic metadata.')
                    if digest(Path(program))!=ids[program]:
                        errors.append('generator changed while rebuilding')
            except subprocess.TimeoutExpired:
                errors.append('generator exceeded 60 s replay')
    # Compare existing receipts without ever executing their scripts at finish.
    hashes={os.path.abspath(k):v for k,v in ids.items()}
    def fingerprint(name):
        if name not in hashes:
            hashes[name]=digest(Path(name)) if Path(name).is_file() else None
        return hashes[name]
    receipt=None
    if run and not errors:
        script=os.path.abspath(run['script'])
        sources=[os.path.abspath(s) for s in run['sources']]
        if not script.endswith('.py') or not sources or not ids or set(sources) & set(hashes) or script in (*sources,*hashes):
            errors.append('Supply distinct original source files, check script and saved deliverables.')
        else:
            scope={p:fingerprint(p) for p in [script,*sources,*map(os.path.abspath,ids)]}
            receipt=dict(script=script,scope=scope,outputs=list(map(os.path.abspath,ids)),passed=False)
            try:
                if not all(scope.values()):
                    raise ValueError('missing verification input')
                with tempfile.TemporaryFile() as log:
                    proc=subprocess.run([sys.executable,script],stdout=log,stderr=subprocess.STDOUT,timeout=60)
                    log.seek(max(0,log.tell()-2400))
                    tail=log.read().decode(errors='replace').strip()
                if proc.returncode:
                    raise ValueError(tail[-800:] or f'exit {proc.returncode}')
                result=json.loads(tail.split('\n')[-1])
                if not isinstance(result,dict) or result.get('passed') is not True or not isinstance(result.get('detail'),str) or not result['detail'].strip():
                    raise ValueError(tail[-800:] or 'no verdict')
                if any(not Path(k).is_file() or digest(Path(k))!=v for k,v in scope.items()):
                    raise ValueError('check changed a bound file')
                receipt.update(passed=True,detail=str(result['detail'])[:600])
            except (OSError,ValueError,subprocess.TimeoutExpired) as exc:
                errors.append(f'{script}: verification failed: {exc}')
    stale={}
    current=set(map(os.path.abspath,ids))
    for record in checks:
        if not record['passed']:
            stale[record['script']]=['previous check failed']
        else:
            diff=sorted(current.symmetric_difference(record['outputs']))
            diff.extend(p for p,v in record['scope'].items() if fingerprint(p)!=v and p not in diff)
            if diff:
                stale[record['script']]=diff[:8]
    # Clean summaries stay visible without counting as findings.
    info=[n for n in notes if 'Proximity screen' in n and 'split groups 0 ' in n and
          'detached endpoint candidates 0/' in n]
    notes=[n for n in notes if n not in info]
    return dict(errors=errors[:12],notes=notes[:12],info=info[:6],counts=[len(errors),len(notes)],
                checked=list(ids),files=len(ids),version=hashlib.sha256(json.dumps(ids,sort_keys=True).encode()).hexdigest(),
                focus=focus,receipt=receipt,stale=stale,replay=rebuilt)


def drawing(path,mode,page,dpi,box,query,out):
    p=Path(path).resolve()
    if page<1 or mode not in ('info','text','render'):
        raise ValueError('invalid page or mode')
    dpi=min(400,max(72,dpi))
    if mode=='render':
        return view([str(p),page,*(box or [])],out,dpi)
    query=query.casefold()
    ext=p.suffix.lower()
    if ext=='.pdf':
        try:
            import fitz
        except ImportError:
            if mode=='info':
                print(subprocess.check_output(['pdfinfo',str(p)],text=True)[:1200])
                if not query:
                    return
            args=[] if mode=='info' else ['-f',str(page),'-l',str(page),'-bbox']
            raw=subprocess.check_output(['pdftotext',*args,str(p),'-'],timeout=50)
            if mode=='info':
                print('matching pages',[i for i,s in enumerate(raw.decode(errors='replace').split('\f'),1) if query in s.casefold()][:100])
                return
            node=ET.fromstring(raw).find('.//{*}page')
            w,h=float(node.get('width')),float(node.get('height'))
            words=((x.text or '',*(float(x.get(k)) for k in ('xMin','yMin','xMax','yMax'))) for x in node.findall('.//{*}word'))
        else:
            doc=fitz.open(p)
            if mode=='info':
                print('pages',len(doc),'matching',[i for i,pg in enumerate(doc,1) if query and query in pg.get_text().casefold()][:100])
                return
            pg=doc[page-1]
            w,h=pg.rect.width,pg.rect.height
            words=((v[4],*v[:4]) for v in pg.get_text('words'))
        print('page',page,'size',w,h)
        hits=[]
        for word,*coords in words:
            if query and query not in word.casefold():
                continue
            rect=[round(v/d,5) for v,d in zip(coords,(w,h,w,h))]
            if box and (rect[2]<box[0] or rect[3]<box[1] or rect[0]>box[2] or rect[1]>box[3]):
                continue
            hits.append([word,*rect])
            if len(hits)==150:
                print('partial, narrow the query or crop')
                break
        print(json.dumps(hits,ensure_ascii=False))
    elif ext=='.dxf':
        import ezdxf
        from ezdxf import bbox
        doc=ezdxf.readfile(p)
        m=doc.modelspace()
        bounds=bbox.extents(m,fast=True)
        print('version',doc.dxfversion,'entities',len(m),'modelspace bounds',bounds)
        print('types',Counter(e.dxftype() for e in m).most_common(30))
        print('layers',Counter(e.dxf.layer for e in m).most_common(40))
        matches=0
        for e in m.query('TEXT MTEXT INSERT ATTRIB'):
            kind=e.dxftype()
            if kind=='INSERT':
                value=' '.join([e.dxf.name]+[f'{a.dxf.tag}={a.dxf.text}' for a in e.attribs])
            else:
                value=e.plain_text() if kind=='MTEXT' else e.dxf.text
            if query in (value+' '+e.dxf.layer).casefold():
                print(e.dxf.layer,tuple(e.dxf.insert),value[:500])
                matches+=1
                if matches>=120:
                    print('partial')
                    break
    else:
        with p.open('rb') as f:
            header=f.read(24)
        print(p.name,p.stat().st_size,'bytes')
        if header.startswith(b'\x89PNG'):
            print('pixels',int.from_bytes(header[16:20],'big'),int.from_bytes(header[20:24],'big'))
        print('Use render for lettering and details.')


def view(args,out,dpi=200):

    p=Path(args[0])
    page=int(args[1]) if len(args)>1 else 1
    box=list(map(float,args[2:6]))
    if box and (len(box)!=4 or not (0<=box[0]<box[2]<=1 and 0<=box[1]<box[3]<=1)):
        raise ValueError('expected normalized left top right bottom')
    if p.suffix.lower()=='.pdf':
        try:
            import fitz
        except ImportError:
            # Office task images provide Poppler. Render one page and crop in pixels.
            size=min(4400,round(dpi*(16 if box else 10)))
            flags=['-f',str(page),'-l',str(page)]
            subprocess.run(['pdftoppm',*flags,'-scale-to',str(size),'-singlefile','-png',
                            str(p.resolve()),str(Path(out).with_suffix(''))],timeout=45,check=True)
            if box:
                png_crop(Path(out),box,out)
            text=subprocess.run(['pdftotext',*flags,str(p.resolve()),'-'],capture_output=True,timeout=20)
            print('page',page,text.stdout[:3400].decode(errors='replace'),'\nFILE',out)
            return
        doc=fitz.open(p)
        pg=doc[page-1]
        w,h=pg.rect.width,pg.rect.height
        rect=fitz.Rect(*[v*d for v,d in zip(box,[w,h,w,h])]) if box else pg.rect
        scale=min(dpi/72,3200/max(rect.width,rect.height))
        pg.get_pixmap(clip=rect,matrix=fitz.Matrix(scale,scale)).save(out)
        print('page',page,'of',len(doc),'clip',rect,'words',str(pg.get_text('words',clip=rect))[:3400])
    elif p.suffix.lower()=='.dxf':
        import ezdxf
        from ezdxf.addons.drawing import Frontend, RenderContext, layout
        from ezdxf.addons.drawing.pymupdf import PyMuPdfBackend, is_pymupdf_installed
        if not is_pymupdf_installed:
            print('DXF preview needs PyMuPDF. Showing vector data.')
            drawing(p,'text',1,dpi,None,'',out)
            return
        doc=ezdxf.readfile(p)
        target=PyMuPdfBackend()
        Frontend(RenderContext(doc),target).draw_layout(doc.modelspace())
        page=layout.Page(254,254)
        Path(out).write_bytes(target.get_pixmap_bytes(page,dpi=min(320,dpi)))
        if box:
            from PIL import Image
            with Image.open(out) as im:
                im.crop(tuple(round(v*d) for v,d in zip(box,im.size*2))).save(out)
    else:
        try:
            from PIL import Image
            im=Image.open(p)
            if box:
                im=im.crop(tuple(round(v*d) for v,d in zip(box,im.size*2)))
            im.thumbnail((2200,2200))
            im.save(out)
        except ImportError:
            if not box and p.suffix.lower() in ('.jpg','.jpeg','.png'):
                print('FILE',p.resolve())
                return
            png_crop(p,box,out)
    print('FILE',out)


def png_crop(p,box,out):
    """Decode a rectangular window of an 8-bit non-interlaced RGB(A) drawing."""
    import zlib,struct
    raw=p.read_bytes()
    w,h,depth,mode,_,_,inter=struct.unpack_from('>IIBBBBB',raw,16)
    if depth!=8 or inter or mode not in (2,6) or raw[:8]!=b'\x89PNG\r\n\x1a\n':
        raise ValueError('Requires Pillow for this image encoding')
    step=4 if mode==6 else 3
    x,y,r,b=[round(v*d) for v,d in zip(box or [0,0,1,1],[w,h,w,h])]
    pos=8
    buf=bytearray()
    while pos<len(raw):
        n,kind=struct.unpack_from('>I4s',raw,pos)
        if kind==b'IDAT':
            buf.extend(raw[pos+8:pos+8+n])
        pos+=12+n
    data=zlib.decompress(buf)
    stride=w*step
    prev=bytearray(stride)
    pixels=bytearray()
    for j in range(b):
        start=j*(stride+1)
        f=data[start]
        row=bytearray(data[start+1:start+1+stride])
        if f:
            for i,v in enumerate(row):
                a=row[i-step] if i>=step else 0
                up=prev[i]
                if f==4:
                    left=prev[i-step] if i>=step else 0
                    da,db,dc=abs(up-left),abs(a-left),abs(a+up-2*left)
                    pred=a if da<=min(db,dc) else up if db<=dc else left
                else:
                    pred=(0,a,up,(a+up)//2)[f]
                row[i]=(v+pred)&255
        if j>=y:
            pixels.extend(b'\0'+row[x*step:r*step])
        prev=row
    def chunk(kind,payload):
        return struct.pack('>I',len(payload))+kind+payload+struct.pack('>I',zlib.crc32(kind+payload))
    Path(out).write_bytes(raw[:8]+chunk(b'IHDR',struct.pack('>II',r-x,b-y)+raw[24:29])+
                          chunk(b'IDAT',zlib.compress(pixels))+chunk(b'IEND',b''))


if __name__=='__main__':
    action,root,*args=sys.argv[1:]
    root=Path(root)
    if action=='drawing':
        drawing(*json.loads(args[0]),str(root/'view.png'))
    elif action=='compare':
        print(json.dumps(compare(*args)))
    elif action=='route':
        problems,hints=[],[]
        ifc(Path(args[0]),args[0],problems,hints,json.loads(Path(args[1]).read_text()) if len(args)>1 else None)
        print(json.dumps(dict(errors=problems,notes=hints)))
    elif action=='start':
        state=inventory(json.loads(args[0]))
        (root/'start.json').write_text(json.dumps(state.pop('start')))
        print(json.dumps(state))
    else:
        spec,extra,*verification=json.loads(args[0])
        report=audit(spec,extra,json.loads((root/'start.json').read_text()),*verification)
        print('RESULT '+json.dumps(report))
