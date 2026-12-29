# Modifications Copyright 2026 Omar Mohamed
# farrz-ple: use the R2 generator classifier with the native output contract.
"""Read explicit output requests. The agent can add further paths at issue time."""
import re


def replay_program(brief: str) -> str:
  """Only a requested generator with a repeatable output contract."""
  # Normalize explicit instructions, never infer a command from a source filename alone.
  text = re.sub(r"[ \t]+", " ", brief.replace("\x60", ""))
  text = re.sub(r"(?i)\bthe deliverable must be ", "Deliver ", text)
  text = re.sub(r"(?im)^([ \t]*(?:a |the )?(?:python )?(?:script|program|generator) (?:named |called |at )?\S+\.py) (?:must|shall) ",
                r"Submit \1 that ", text)
  text = re.sub(r"(?im)^generate (an? ifc\w*) (?:with|using) (.*?\.py) (?:accepting|using) ",
                r"Submit \2 that writes \1 to ", text)
  match = re.search(
      r"(?im)(?:^|[.!?:;] )[\s*#>-]*(?:(?:please )?(?:submit|deliver|provide|return|create|write|(?:your |the )?deliverable is) "
      r"(?:(?:a|the|an|one) )?|(?:one |a )?(?=self-contained |standalone ))"
      r"(?:(?:standalone|self-contained|executable|python|r|shell|bash|javascript|script|program|generator|at|as|named|called) ){0,6}"
      r"([\w./-]+\.(?:py|js|sh|r|jl|rb))\b", text)
  if match and ".." not in match[1].split("/"):
    contract = text[match.start():match.end()+400].lower()
    if (re.search(r"\b(?:writes?|generates?|outputs?|produces?|exports?|builds?)\b", contract)
        and re.search(r"\b(?:argv|output (?:path|argument|file)|first (?:positional )?argument|command.line argument|headless)\b|--out\b", contract)):
      return match[1]
  return ""


def requirements(text):
    plain = text.replace("**", "").replace('\x60', '')
    paths = []
    verbs = (r"(?i)\b(?:save(?:d)?(?: [\w -]{1,55}?)? (?:as|under)|"
             r"(?:write|send) (?:your |the |the final )?deliverable to|"
             r"(?:file|document) named|submit|(?:script|program|generator) at|"
             r"(?:write|deliver|provide|return|create) (?:a |the )?(?:[\w-]+ ){0,4})")
    for hit in re.finditer(verbs + r"\s*([./\w-]+(?:\.\w{1,7}|/))(?=\s|[.,;]|$)", plain):
        path = hit[1]
        if re.search(r"(?i)(never|not|don't|no need to)\s+$", plain[:hit.start()]):
            continue
        if '..' in path.split('/') or path in ('/', './') or re.match(r'(?i)\s+or\b', plain[hit.end():]):
            continue
        if path not in paths:
            paths.append(path)
    paths = [p for p in paths if not any(q.startswith('/') and q.endswith('/'+p) for q in paths)]
    program = replay_program(text)
    if program and program not in paths:
        paths.append(program)
    makes = bool(program)
    model = re.search(r'(?i)\bdefault\s+([\w./-]+\.ifc)\b', plain)
    context = plain[max(0,plain.find(program)-60):plain.find(program)+400] if program else ''
    positional = re.search(r'(?i)argv\[1\]|first (?:positional |command.line )?argument', context)
    replay = program if (program.endswith('.py') and positional and re.search(r'(?i)\bifc\w*', context)
                         and not re.search(r'--out(?:put)?\b', context)) else ''
    # Only explicit member edits are mandatory. Unchanged reference attachments are legal.
    for hit in re.finditer(r'(?im)(?:^|[.:;]\s+)(?:please |must )?(?:update|revise|modify|edit) ([\w./-]+\.\w+)\b', plain):
        child = hit[1]
        if '..' not in child.split('/') and child not in paths and any(
                p.endswith('/') and child.startswith(p) for p in paths):
            paths.append(child)
    limit = re.search(r'(?i)overlap\w*[^.\n]{0,60}(?:>|more than)\s*(\d+(?:\.\d+)?)\s*mm\b',plain)
    return dict(paths=paths, generator=makes, replay=replay, model=model[1] if model else '',
                penetration_m=float(limit[1])/1000 if limit else None,
                packages={p: archive(text[text.find(p):]) for p in paths if p.endswith('.zip')})


def archive(text):
    groups = []
    text = text.replace('**', '')
    for match in re.finditer(r'\(([\w-]+)(\.\w+), (\.\w+) or (\.\w+)\)', text.replace('\x60','')):
        groups.append([match[1]+ext for ext in match.groups()[1:]])
    prefix = re.search(r'(?i)leading \x60([\w.-]+/)\x60 directory.{0,50}(?:tolerated|allowed)', text)
    ignore = False
    for line in text.splitlines():
        if re.match(r'^(?:#|\w.*:\s*$)',line):
            ignore = bool(re.match(r'(?i)^[# ]*(inputs?|input documents?|examples?|references?)\s*:?\s*$',line))
        if ignore:
            continue
        m = re.search(r'(?:^\s*[# ]*(?:\d+[.)]|[-*|])\s*|\.zip\x60 containing )\x60([\w.-]+(?:\.\w{1,8}|/))\x60(.*)',line)
        if not m or re.search(r'(?i)\b(optional|or|if applicable|if needed|if required|example only|input only|not required)\b', m[2][:45]):
            continue
        name = m[1]
        if name.endswith('/'):
            ext = re.search(r'one \x60(\.\w+)\x60 per', m[2])
            if ext:
                groups.append([name+'*'+ext[1]])
            continue
        names = [name]
        for var, values in re.findall(r'\b([A-Z]) in \{([\w, -]+)\}',text):
            if '_'+var+'.' in name:
                names = [name.replace('_'+var+'.','_'+item.strip()+'.') for item in values.split(',')]
        for n in names:
            if [n] not in groups:
                groups.append([n])
    return dict(groups=groups, prefix=prefix[1] if prefix else '')
