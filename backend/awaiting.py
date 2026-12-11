"""« Attend ta réponse » : la réponse finale d'une IA se termine-t-elle par une question ou une demande d'accord ?

Une session « Confier à Claude » qui finit par « Je pousse la branche ? » ou « Dis-moi si je continue » n'est pas
finie : elle attend. Sans ce repérage, Nova notifiait « Claude a fini le ticket » et le ticket restait en plan.

Seul le dernier paragraphe de texte compte (une question au milieu d'un compte rendu n'est pas une attente), et au
plus ses quatre dernières lignes ; un bloc de code final est sauté (« tu valides ? » suivi de la commande). Le code
(`…`, blocs ```) et les citations (« … », "…", lignes « > ») sont retirés avant la lecture : une question citée,
celle d'un message d'interface ou celle d'un texte piégé que l'IA signale, n'est pas la sienne. Les formules de
politesse (« dis-moi si tu veux autre chose », « let me know if anything else ») ne comptent pas, ni une phrase
qui dit ne PAS attendre d'accord (« sans attendre ton feu vert »). Les expressions viennent de l'appli de pilotage
du travail (desktop/awaiting.go), en français et en anglais, sans accents.
"""

from __future__ import annotations

import re
import unicodedata

MAX_TEXT = 160

_APPROVAL = re.compile(
    r"feu vert|green light"
    r"|j'attends (ton|ta|tes|votre|vos|un|une|le|la) (accord|validation|reponse|retour|go|confirmation|decision"
    r"|instructions?|aval|ok|recette|avis|choix|relecture)\b"
    r"|en attente de (ton|ta|tes|votre|vos) (accord|validation|reponse|retour|go|confirmation|decision"
    r"|instructions?|aval|ok)\b"
    r"|\bdis[- ]moi\b|\bdites[- ]moi\b|\bveux[- ]tu\b|\btu veux que\b|\bvoulez[- ]vous\b|\bsouhaites[- ]tu\b"
    r"|\btu souhaites que\b"
    r"|\bon y va \?|\bje (commite|commit|pousse|push|merge|fusionne|lance|continue|procede|poursuis)\b[^.!?]*\?"
    r"|\bconfirme[sz]?[- ](moi|nous)\b|\b(tu|vous) confirme[sz]?\b|\b(peux|pouvez)[- ](tu|vous) confirmer\b"
    r"|\bmerci de confirmer\b"
    r"|\b(waiting|wait) for your (approval|go[- ]ahead|go|confirmation|answer|input|reply|feedback|decision)\b"
    r"|\bawaiting your\b"
    r"|\blet me know\b|\bdo you want me to\b|\bwould you like me to\b|\bshall i\b|\bshould i\b|\bplease confirm\b"
    r"|\bok to (push|commit|proceed|merge|continue)\b"
    r"|\b(pas|rien|jamais) sans (ton|ta|tes|votre|vos) (accord|feu vert|validation|confirmation|aval|go|ok)\b"
)
# Accord dit inutile : « sans demander ton feu vert », « je n'ai pas attendu », « pas besoin de ta validation ».
_NOT_NEEDED = re.compile(
    r"\bsans (me |te |vous )?(avoir )?(demander|attendre|solliciter|redemander|attendu|demande)?\s*"
    r"(ton|ta|tes|votre|vos|le|un|une|d'|de)?\s*(feu vert|accord|validation|confirmation|aval|go)\b"
    r"|\b(pas|plus) (besoin )?(de |d')?(ton|ta|votre)?\s*(feu vert|accord|validation|confirmation)\b"
    r"|\bn'?(attend|attends|attendra|attendrai)s? pas\b|\bn'?(ai|avons) pas attendu\b"
    r"|\bwithout (asking|waiting)\b|\bno need (for|to wait)\b|\bdidn'?t wait\b"
)
# Politesse de fin, qui propose sans attendre : « dis-moi si tu veux autre chose », « dis-moi si ça te convient »,
# « let me know if you'd like any changes ».
_POLITE = re.compile(
    r"\bautre chose\b|\bquoi que ce soit\b|\bn'?hesite pas\b|\bsi (tu as |t'as )?(besoin|des questions)\b"
    r"|\bsi quelque chose\b|\bsi (ca|cela) te (va|convient|plait)\b"
    r"|\bdes (ajustements|modifications|changements|retouches|ameliorations)\b"
    r"|\banything else\b|\bif you (need|have) (anything|any questions|questions)\b|\bif anything\b"
    r"|\bif you have any\b|\bif you'?d like\b|\bif you want me to\b|\bany (other |further )?changes\b"
)
# Action précise proposée : un verbe de livraison en question. Elle l'emporte sur une politesse ou un « pas besoin »
# ailleurs dans la phrase (« Je pousse, ou tu veux autre chose avant ? », « pas pour les tests, mais je merge ? »).
_ACTION = re.compile(
    r"\bje (commite|commit|pousse|push|merge|fusionne|lance|deploie|continue|procede|poursuis)\b[^.!?]*\?"
    r"|\b(veux[- ]tu|tu veux|souhaites[- ]tu) que je (commite|pousse|merge|fusionne|lance|deploie)\b[^.!?]*\?"
    r"|\b(shall|should) i (push|merge|commit|deploy|proceed)\b|\bok to (push|commit|proceed|merge|continue)\b"
)
# « Je ne merge pas sans ton accord » : l'accord est attendu, ce n'est pas un « sans ton accord » de renonciation.
_NEEDS = re.compile(r"\b(pas|rien|jamais|plus) sans\b|\b(won'?t|will not|not) \w+( \w+)? without\b")

_TRAIL_CHARS = set(" \t*_\"'»)")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
# Discours rapporté (« le mail disait : … ») et réponse qui suit une question rhétorique (« Non, … »).
_REPORTED = re.compile(r"\b(disait|demandait|dit|demande|ecrit|ecrivait|said|says|wrote|asks|asked)\s*:")
_ANSWER = re.compile(r"(non|oui|no|yes|en fait|finalement|actually)\b")
_CODE_BLOCK = re.compile(r"```.*?(```|$)", re.S)
_INLINE_CODE = re.compile(r"`[^`\n]*`")
_QUOTED = re.compile(r"«[^»]*»|“[^”]*”|\"[^\"\n]*\"")


def _fold(text: str) -> str:
    """Minuscules, sans accents, apostrophes et espaces typographiques ramenés aux simples."""
    text = text.replace("’", "'").replace("‘", "'").replace(" ", " ").replace(" ", " ")
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def _strip_trail(line: str) -> str:
    end = len(line)
    while end and (line[end - 1] in _TRAIL_CHARS or unicodedata.category(line[end - 1]) in {"So", "Sk", "Cf", "Mn"}
                   or line[end - 1].isspace()):
        end -= 1
    return line[:end]


def _waives(folded: str) -> bool:
    """Politesse ou accord dit inutile, sans action précise proposée à côté ni « pas sans ton accord »."""
    if _ACTION.search(folded):
        return False
    return bool(_POLITE.search(folded) or (_NOT_NEEDED.search(folded) and not _NEEDS.search(folded)))


def _asks(sentence: str) -> bool:
    folded = _fold(sentence)
    return bool(_APPROVAL.search(folded)) and not _waives(folded) and not _REPORTED.search(folded)


def _short(text: str) -> str:
    return text if len(text) <= MAX_TEXT else text[: MAX_TEXT - 1].rstrip() + "…"


_BULLET = re.compile(r"^(?:[-*+]|\d+[.)]|#+)\s+")


def _last_text_paragraph(reply: str) -> list[tuple[str, str]]:
    """Lignes du dernier paragraphe de texte (bloc de code final sauté), chacune en deux versions : telle qu'on
    l'affiche, et sans code ni citations pour la lecture."""
    text = _CODE_BLOCK.sub("\n\n", reply)
    paragraphs: list[list[tuple[str, str]]] = [[]]
    for raw in text.splitlines():
        line = _BULLET.sub("", raw.strip())
        if not line:
            if paragraphs[-1]:
                paragraphs.append([])
            continue
        if line.startswith(">"):   # citation Markdown
            continue
        clean = _QUOTED.sub("", _INLINE_CODE.sub("", line)).strip()
        if clean:
            paragraphs[-1].append((line, clean))
    paragraphs = [p for p in paragraphs if p]
    return paragraphs[-1][-4:] if paragraphs else []


def _sentences(text: str) -> list[str]:
    # Une « phrase » sans lettre (emoji seul après le point d'interrogation) n'en est pas une.
    return [s for s in _SENTENCE_END.split(" ".join(text.split())) if any(c.isalnum() for c in s)]


def detect(reply: str) -> dict[str, str] | None:
    """{"kind": "approval" | "question", "text": phrase} si la réponse finit en attendant l'utilisateur. Le texte
    est celui de la réponse (code compris : « lance `gh auth login` ? »), pour la notification."""
    tail = _last_text_paragraph(reply or "")
    if not tail:
        return None
    sentences = _sentences(" ".join(clean for _, clean in tail))
    shown = _sentences(" ".join(line for line, _ in tail)) or sentences

    def text_from(i: int) -> str:
        """Les phrases affichées depuis la i-ème avant la fin (1 = la dernière)."""
        return _short(" ".join(shown[-i:]))

    # Seules les deux dernières phrases comptent : une question plus haut, rapportée (« le mail disait : … ? ») ou
    # suivie de sa réponse (« … ? Non, je laisse la PR ouverte. »), n'est pas une attente.
    last_two = sentences[-2:]
    for i, sentence in enumerate(last_two):
        answered = i == 0 and len(last_two) == 2 and _ANSWER.match(_fold(last_two[1]))
        if _asks(sentence) and not answered:
            return {"kind": "approval", "text": text_from(len(last_two) - i)}
    last = sentences[-1] if sentences else ""
    folded = _fold(last)
    if _strip_trail(tail[-1][1]).endswith("?") and not _waives(folded) and not _REPORTED.search(folded):
        return {"kind": "question", "text": text_from(1)}
    return None
