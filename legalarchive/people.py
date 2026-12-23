"""Document-local Chinese PERSON recognizer. Input offsets refer to normalized text."""
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache
import re
from .charner import spans as char_spans


REPRESENTATIVE = ("法定代表人", "法人代表")
ROLE = re.compile(
    r"法定代表人|法人代表|诉讼代表人|委托诉讼代理人|委托代理人|代理人|"
    r"委托人|受托人|被告人?|原告|被?上诉人|被?申请人|被执行人|申请执行人|"
    r"审判长|审判员|书记员|证人|鉴定人|经办人|承办人|联系人|负责人|"
    r"代理律师|承办律师|辩护人|当事人|姓名|签收人|收款人|律师")
PERSON_FORM = re.compile(r"[\u3400-\u9fff]{2,5}|[\u3400-\u9fff]{1,7}(?:·[\u3400-\u9fff]{1,7}){1,3}")
HAN = re.compile(r"[\u3400-\u9fff]")
ORG_END = re.compile(r"(?:公司|法院|检察院|事务所|委员会|银行|支行|集团|中心|学校|协会|分局|医院|合作社|人民政府)")
PERSON_LABELS = ("人名","法定代表人")


@dataclass(frozen=True)
class Person:
    start: int
    end: int
    score: float
    representative: bool
    strong: bool
    role: bool
    method: str


@lru_cache(maxsize=1)
def _model():
    import zh_core_web_sm
    return zh_core_web_sm.load(exclude=["tok2vec","tagger","parser","senter","attribute_ruler"])


# The worker serves exactly one file, is killed on file close and never serializes this cache.
_CACHE = OrderedDict()


def _infer(texts):
    unique = dict.fromkeys(texts)
    results = {}
    unseen = []
    for text in unique:
        if text in _CACHE:
            _CACHE.move_to_end(text)
            results[text] = _CACHE[text]
        else:
            unseen.append(text)
    if not unseen:
        return results
    nlp = _model()
    ner = nlp.get_pipe("ner")
    for offset in range(0,len(unseen),32):
        batch = unseen[offset:offset+32]
        docs = [nlp.make_doc(t) for t in batch]
        beams = ner.beam_parse(docs, beam_width=8, beam_density=.001)
        for doc,text,scores in zip(docs,batch,ner.scored_ents(beams)):
            # Sum of surviving beam weights supporting the exact span, not a calibrated probability.
            spans = []
            for (a,b,kind),value in scores.items():
                if kind in ("PERSON","ORG","GPE","FAC") and value>=.04:
                    span = doc[a:b]
                    spans.append((span.start_char,span.end_char,kind,min(1.,float(value))))
            results[text] = _CACHE[text] = spans
            if len(_CACHE)>4096:
                _CACHE.popitem(last=False)
    return results


def _windows(line):
    # Overlap long segments to retain titles and entities across artificial cuts.
    for start in range(0,len(line),224):
        piece = line[start:start+256]
        if len(HAN.findall(piece))>=2:
            yield start,piece
        if start+256>=len(line):
            break


@lru_cache(maxsize=4096)
def _characters(text):
    return {(a,b):score for a,b,score in char_spans(text)}


def identify(lines, mode="precise"):
    """Classify in batches. No pattern or legal title alone can generate a person."""
    pieces = []
    texts = []
    for row,line in enumerate(lines):
        for base,text in _windows(line):
            prefix = ""
            if base==0 and row:
                prev = lines[row-1].rstrip(":")
                if ROLE.fullmatch(prev):
                    prefix = prev+":"
            view = prefix+text
            roles = {}
            for m in ROLE.finditer(view):
                offset = m.end()
                colon = view[offset:offset+1]==":"
                start = offset+int(colon)
                roles[start] = (m.group(),colon)
                # A second tokenization for compact legal fields, with a boundary
                # between title and value. Keep an explicit offset for the inserted colon.
                if not colon and m.group()!="律师" and start<len(view):
                    texts.append(view[:start]+":"+view[start:])
            texts.append(view)
            pieces.append((row,base-len(prefix),view,roles))
    evidence = _infer(texts)
    raw = [dict() for _ in lines]
    for row,base,view,roles in pieces:
        spans = evidence[view]
        options = {(a,b):s for a,b,k,s in spans if k=="PERSON"}
        blocks = [(a,b) for a,b,k,s in spans if k in ("ORG","FAC") and s>=.65]
        chars = _characters(view)
        for start,(role,colon) in roles.items():
            if not colon and role!="律师" and start<len(view):
                for a,b,k,s in evidence[view[:start]+":"+view[start:]]:
                    if k=="PERSON" and a==start+1 and s>=.5:
                        options[start,b-1] = max(s,options.get((start,b-1),0))
        for a,b in sorted(options.keys()|chars.keys()):
            beam = options.get((a,b),0)
            crf = chars.get((a,b),0)
            name = view[a:b]
            if (a+base<0 or not PERSON_FORM.fullmatch(name) or ROLE.fullmatch(name)
                    or name.endswith(("律师","法官","先生","女士","代表人"))):
                continue
            role,colon = roles.get(a,("",False))
            tail = re.split(r"[,。;:、()]",view[b:b+18],maxsplit=1)[0]
            if ORG_END.search(name+tail) and not tail.startswith(("系","与","向","在","于","诉","任","为")):
                continue
            bare = view.strip("。,:;、")==name
            context = bool(role and (role!="律师" or colon))
            boundary = not tail or tail.startswith(("先生","女士","律师","于","向","与","系","诉","为","出庭",
                        "到庭","应","已","提","记录","参加","称","签","陈述","表示","电话","身份","性别","职务"))
            agreement = crf>=.60 and beam>=.45
            strong = boundary and not bare and ((agreement and max(crf,beam)>=.9)
                      or (context and crf>=.97 and beam>=.1)
                      or (context and colon and max(crf,beam)>=.985 and not tail))
            if a>0 and view[a-1:a] in ("号","证") and not context and not agreement:
                continue
            legal_action = tail.startswith(("向","于","诉","与","已","提交","出庭","参加","签署","应","先生","女士"))
            if any(l<=a and b<=r for l,r in blocks) and not (crf>=.94 and (legal_action or context)):
                continue
            if mode=="precise":
                if bare or not boundary or not (agreement or (context and (crf>=.83 or beam>=.84))
                            or (legal_action and crf>=.96)
                            or (beam>=.95 and len(view)>len(name)+1)):
                    continue
            elif not ((beam>=.32 and (boundary or crf>.5)) or (crf>=.67 and boundary)
                      or (context and boundary and beam>=.09)):
                continue
            method = "CRF" if crf>=beam else "spaCy"
            if agreement:
                method += "·双模型一致"
            person = Person(a+base,b+base,max(beam,crf),role in REPRESENTATIVE,strong,context,method)
            key = person.start,person.end
            if key not in raw[row] or raw[row][key].score<person.score:
                raw[row][key] = person
    output = []
    for choices in raw:
        kept = []
        for p in sorted(choices.values(),key=lambda t:(not t.strong,-t.score,t.start)):
            if not any(p.start<other.end and other.start<p.end for other in kept):
                kept.append(p)
        output.append(sorted(kept,key=lambda t:t.start))
    return output
