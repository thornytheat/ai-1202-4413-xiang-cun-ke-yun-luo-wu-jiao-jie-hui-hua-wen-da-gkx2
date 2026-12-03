from collections import defaultdict
from unicodedata import category

from .contracts import LostPropertyTermsLexeme, fold


def tokenize(text):
    import re

    normalized = []
    locations = []
    left = 0
    for index in range(1,len(text)+1):
        if index != len(text) and (category(text[index]).startswith('M') or text[index] == '\u200d'):
            continue
        converted = fold(text[left:index])
        normalized.append(converted)
        locations.extend([(left,index)] * len(converted))
        left = index
    terms = []
    for group in re.finditer(r'[a-z0-9]+|[^a-z0-9]', ''.join(normalized)):
        label = group.group()
        if label.isalnum() or category(label[0])[0]=='S':
            terms.append(LostPropertyTermsLexeme(label,locations[group.start()][0],locations[group.end()-1][1]))
    return tuple(terms)


def token_values(text):
    return tuple(token.text for token in tokenize(text))


def match_table(tokens, rules):
    nodes = {}
    for clause in rules:
        path = nodes
        for part in token_values(clause.source):
            path = path.setdefault(part, {})
        path.setdefault(None,[]).append(clause)
    found = defaultdict(list)
    for start in range(len(tokens)):
        if start and tokens[start-1].end > tokens[start].start:
            continue
        node = nodes
        for cursor in range(start, len(tokens)):
            node = node.get(tokens[cursor].text)
            if node is None:
                break
            right = cursor+1
            if right == len(tokens) or tokens[cursor].end <= tokens[right].start:
                found[start].extend((right,clause_record) for clause_record in node.get(None, ()))
    return {start:clause_entries for start,clause_entries in found.items() if clause_entries}


def compile_rules(handbook_rows):
    active = {}
    for rule in handbook_rows:
        signature = (rule.scope, token_values(rule.source))
        old = active.get(signature)
        if old is None or (-rule.priority, rule.target, rule.source) < (-old.priority, old.target, old.source):
            active[signature] = rule
    return tuple(active[k] for k in sorted(active))


def rewrite_spans(tokens, rules):
    """Make named overrides win before filling gaps with more general terms."""
    clause_hits = match_table(tokens, rules)
    proposals = sorted(((-rule.priority, -(end - start), start, end, rule.target)
                        for start, clause_candidates in clause_hits.items() for end, rule in clause_candidates))
    used = set()
    results = []
    for _, _, start, end, term in proposals:
        covered = set(range(start, end))
        if used.intersection(covered):
            continue
        used.update(covered)
        results.append((tokens[start].start, tokens[end - 1].end, term))
    return sorted(results)
