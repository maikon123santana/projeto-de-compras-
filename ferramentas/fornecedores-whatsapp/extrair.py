#!/usr/bin/env python3
"""Junta contatos e conversas do WhatsApp em uma planilha de fornecedores para uma pessoa conferir.

Uso:
  python3 -I extrair.py --fornecedores fornecedores.csv --saida pasta \\
      [--contatos contatos.csv|.vcf ...] [--conversas conversa.txt|.zip ...] [--tela tela.json ...] \\
      [--cnpjs-proprios 00000000000000 ...] [--meu-nome "Nome no WhatsApp" ...]

fornecedores.csv: id,name,trading_name,cnpj,pedidos_90d
tela.json: [{"conversa": "...", "campo": "phone", "valor": "...", "data": "AAAA-MM-DD"}]

O programa não envia mensagem, não acessa a internet e não grava no sistema. Dado de pagamento (Pix, conta)
nunca é copiado: a planilha só avisa que ele deve ser pedido pelo link de cadastro. Contato que não combina com
nenhum fornecedor é descartado e só entra na contagem.
"""
import argparse
import csv
import io
import json
import re
import sys
import unicodedata
import zipfile
from collections import defaultdict
from datetime import date
from difflib import SequenceMatcher
from pathlib import Path

LABELS = {
    "phone": "Telefone ou WhatsApp", "email": "E-mail", "cnpj": "CNPJ", "sales_contact": "Nome do contato",
    "minimum_order": "Pedido mínimo", "delivery_days": "Dias de entrega", "payment_terms": "Prazo de pagamento",
}
MAX_TEXT = 50 * 1024 * 1024

LEGAL = {"LTDA", "ME", "EPP", "EIRELI", "SA", "S", "A", "DE", "DA", "DO", "DAS", "DOS", "E", "EM", "LA", "O"}
GENERIC = {
    "COMERCIO", "COM", "REPRESEN", "REPRESENTACOES", "DISTRIBUIDORA", "DISTRIBUIDOR", "DISTR", "DISTRIBUICAO",
    "IMPORTADORA", "IMPORTACAO", "IMPORT", "IMP", "EXP", "FORNECEDOR", "BEBIDAS", "ALIMENTOS", "ALIM", "FOODS",
    "FOOD", "HORTIFRUTI", "QUEIJOS", "LATICINIOS", "SP", "RJ", "BRASIL", "VENDEDOR", "VENDAS", "CASA", "GELO",
    "PRODUTOS", "PROD", "GRAFICA", "PADARIA", "CAFE", "EMPORIO", "BANCA", "AGUAS", "FABRICA", "VAREJISTA",
}
DDD = {int(d) for d in (
    "11 12 13 14 15 16 17 18 19 21 22 24 27 28 31 32 33 34 35 37 38 41 42 43 44 45 46 47 48 49 51 53 54 55 61 62 63 "
    "64 65 66 67 68 69 71 73 74 75 77 79 81 82 83 84 85 86 87 88 89 91 92 93 94 95 96 97 98 99").split()}

EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+", re.ASCII)
CNPJ = re.compile(r"(?<![0-9A-Za-z])[0-9A-Z]{2}\.?[0-9A-Z]{3}\.?[0-9A-Z]{3}/?[0-9A-Z]{4}-?\d{2}(?![0-9A-Za-z])")
PHONE = re.compile(r"(?<![\d.,/-])(?:\+?55[\s.-]?)?\(?0?(\d{2})\)?[\s.-]?(9?\d{4})[\s.-]?(\d{4})(?![\d/]|[.,-]\d)")
PAYMENT = re.compile(r"\bpix\b|ag[eê]ncia|conta corrente|\bc/c\b|dados banc[aá]rios", re.I)
MINIMUM = re.compile(r"(?:pedido|compra|valor)\s+m[ií]nim[oa]\D{0,25}(R\$\s*[\d.]+(?:,\d{2})?|\d+\s*(?:cx|caixas|kg|un)\b)", re.I)
DAYS = r"(?:segunda|ter[cç]a|quarta|quinta|sexta|s[aá]bado|domingo)(?:-feira)?s?"
DELIVERY = re.compile(rf"entreg\w*[^.\n?]{{0,40}}?({DAYS}(?:\s*(?:,|e|a|à|/)\s*{DAYS})*)", re.I)
TERMS = re.compile(r"(?:boleto|prazo|faturad\w+|pagamento)[^.\n?]{0,25}?((?:\d{1,2}\s*[/,e]\s*)*\d{1,2})\s*dias", re.I)
LINE = re.compile(
    r"^\[?(\d{1,2})/(\d{1,2})/(\d{2,4}),?\s+\d{1,2}:\d{2}(?::\d{2})?(?:\s?[AaPp]\.?\s?[Mm]\.?)?\]?\s*(?:-\s*)?(.*)$")
TITLE = re.compile(r"^(?:conversa do whatsapp com|whatsapp chat with|whatsapp chat -|conversa do whatsapp -)\s*", re.I)


def clean(text):
    return re.sub(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]", "", text).replace("\u00a0", " ").replace("\u202f", " ").strip()


def words(text):
    flat = unicodedata.normalize("NFD", text or "").encode("ascii", "ignore").decode().upper()
    return re.findall(r"[A-Z0-9]+", flat)


def key_words(text):
    core = [w for w in words(text) if w not in LEGAL]
    return [w for w in core if w not in GENERIC] or core


def digits(text):
    return re.sub(r"\D", "", text)


def bare_cnpj(text):
    return re.sub(r"[^0-9A-Za-z]", "", text or "").upper()


def valid_cnpj(text):
    value = bare_cnpj(text)
    if not re.fullmatch(r"[0-9A-Z]{12}\d{2}", value) or len(set(value)) == 1:
        return False

    def digit(base):
        total = sum((ord(c) - 48) * (2 + i % 8) for i, c in enumerate(reversed(base)))
        return 0 if total % 11 < 2 else 11 - total % 11
    first = digit(value[:12])
    return value.endswith(f"{first}{digit(value[:12] + str(first))}")


def show_cnpj(value):
    return f"{value[:2]}.{value[2:5]}.{value[5:8]}/{value[8:12]}-{value[12:]}"


def phone(text):
    """Telefone brasileiro como 11 98888-7777, ou None."""
    value = digits(text)
    if len(value) in (12, 13) and value.startswith("55"):
        value = value[2:]
    value = value.removeprefix("0")
    if len(value) not in (10, 11) or int(value[:2]) not in DDD:
        return None
    if (len(value) == 11) != (value[2] == "9" and len(value) == 11) or value[2] in "01" or len(set(value[2:])) == 1:
        return None
    return f"{value[:2]} {value[2:-4]}-{value[-4:]}"


def find_in_text(text, own_cnpjs):
    """(campo, valor) achados em uma mensagem. O texto é só dado: nada nele é executado ou obedecido."""
    found = []
    for hit in CNPJ.findall(text):
        value = bare_cnpj(hit)
        if valid_cnpj(value) and value not in own_cnpjs:
            found.append(("cnpj", show_cnpj(value)))
    rest = CNPJ.sub(" ", text)
    if PAYMENT.search(text):
        # A chave Pix costuma ser um telefone, e-mail ou CPF: não confundir com contato.
        return [f for f in found if f[0] == "cnpj"] + [("payment", "")]
    found += [("email", e.lower().rstrip(".")) for e in EMAIL.findall(rest)]
    rest = EMAIL.sub(" ", rest)
    found += [("phone", p) for m in PHONE.finditer(rest) if (p := phone("".join(m.groups())))]
    found += [("minimum_order", re.sub(r"\s+", " ", m)) for m in MINIMUM.findall(rest)]
    found += [("delivery_days", m.lower()) for m in DELIVERY.findall(rest)]
    found += [("payment_terms", f"{re.sub(r'\s+', ' ', m)} dias") for m in TERMS.findall(rest)]
    return found


def parse_chat(text):
    """[(data, quem, mensagem)] de uma conversa exportada no Android ou no iPhone."""
    messages = []
    for raw in text.splitlines():
        line = clean(raw)
        head = LINE.match(line)
        if head:
            day, month, year, body = head.groups()
            try:
                when = date(int(year) + (2000 if len(year) == 2 else 0), int(month), int(day)).isoformat()
            except ValueError:
                continue
            sender, sep, message = body.partition(": ")
            messages.append([when, sender if sep else "", message if sep else ""])
        elif messages:
            messages[-1][2] += "\n" + line
    return [tuple(m) for m in messages]


def read_text(data):
    for encoding in ("utf-8-sig", "utf-16", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeError:
            continue
    return ""


def load_chat(path):
    title = clean(TITLE.sub("", path.stem))
    if path.suffix.lower() != ".zip":
        return title, read_text(path.read_bytes()), []
    with zipfile.ZipFile(path) as z:
        texts = [i for i in z.infolist() if i.filename.lower().endswith(".txt")]
        cards = [i for i in z.infolist() if i.filename.lower().endswith(".vcf")]
        if not texts:
            raise ValueError(f"{path.name}: não há conversa neste arquivo")
        main = max(texts, key=lambda i: i.file_size)
        if main.file_size > MAX_TEXT:
            raise ValueError(f"{path.name}: conversa grande demais")
        inner = clean(TITLE.sub("", Path(main.filename).stem))
        if inner.lower() not in ("_chat", "chat"):
            title = inner
        return title, read_text(z.read(main)), [read_text(z.read(c)) for c in cards if c.file_size < 1_000_000]


def parse_vcards(text):
    text = re.sub(r"\r?\n[ \t]", "", text)
    for block in re.findall(r"BEGIN:VCARD(.*?)END:VCARD", text, re.S | re.I):
        card = {"name": "", "org": "", "phones": [], "emails": []}
        for line in block.splitlines():
            field, _, value = line.partition(":")
            if "QUOTED-PRINTABLE" in field.upper():
                import quopri
                value = quopri.decodestring(value.encode()).decode("utf-8", "replace")
            base = field.split(";")[0].split(".")[-1].upper()
            value = clean(value.replace("\\,", ","))
            if base == "FN":
                card["name"] = value
            elif base == "ORG":
                card["org"] = value.replace(";", " ").strip()
            elif base == "TEL":
                card["phones"].append(value)
            elif base == "EMAIL":
                card["emails"].append(value)
        yield card


def load_contacts(path):
    text = read_text(path.read_bytes())
    if path.suffix.lower() == ".vcf":
        yield from parse_vcards(text)
        return
    for row in csv.DictReader(io.StringIO(text)):
        def values(*parts):
            return [v.strip() for k, v in row.items() if k and v and all(p in k.lower() for p in parts)]
        name = (row.get("Name") or row.get("Nome") or "").strip() or " ".join(
            v for k in ("First Name", "Middle Name", "Last Name", "Nome próprio", "Sobrenome") if (v := (row.get(k) or "").strip()))
        org = next(iter(values("organization", "name") + values("organização", "nome") + values("empresa")), "")
        split = lambda items: [p.strip() for v in items for p in v.split(":::")]
        yield {
            "name": clean(name), "org": clean(org),
            "phones": split(values("phone", "value") + values("telefone", "valor")),
            "emails": split(values("e-mail", "value") + values("e-mail", "valor")),
        }


class Matcher:
    def __init__(self, suppliers):
        self.suppliers = suppliers
        self.names = [(s, [k for n in (s["name"], s.get("trading_name")) if n for k in [key_words(n)] if k]) for s in suppliers]
        self.by_cnpj = {bare_cnpj(s["cnpj"]): s for s in suppliers if valid_cnpj(s.get("cnpj") or "")}

    def score(self, label, names):
        have = words(label)
        best = 0.0
        for name in names:
            if all(w in have for w in name):
                # Nome curto dentro de um texto maior pode ser coincidência.
                best = max(best, 1.0 if len("".join(name)) >= 4 or have == name else 0.85)
                continue
            if "".join(name) in "".join(have) and len("".join(name)) >= 6:
                best = max(best, 0.95)
                continue
            if all(len(w) >= (4 if len(name) > 1 else 5) for w in name) and have:
                worst = min(max(SequenceMatcher(None, w, h).ratio() for h in have) for w in name)
                best = max(best, worst * 0.95 if worst >= 0.85 else 0)
        return best

    def by_name(self, *labels):
        """(fornecedor ou None, certeza, empatados)"""
        ranked = sorted(((max(self.score(l, names) for l in labels if l), s) for s, names in self.names), key=lambda x: -x[0]) \
            if any(labels) else []
        if not ranked or ranked[0][0] < 0.8:
            return None, 0.0, []
        top = [s for score, s in ranked if score >= ranked[0][0] - 0.02]
        if len(top) > 1:
            # Desempate: o nome inteiro do cadastro aparece, na ordem, no nome do WhatsApp.
            whole = [s for s in top if any(f" {' '.join(words(s['name']))} " in f" {' '.join(words(l))} " for l in labels if l)]
            top = whole if len(whole) == 1 else top
        return (top[0] if len(top) == 1 else None), ranked[0][0], top


def safe_cell(value):
    """Impede que o Excel trate um texto recebido como fórmula."""
    value = re.sub(r"\s+", " ", str(value or "")).strip()
    return "'" + value if value[:1] in "=+-@" else value


def run(args):
    out = Path(args.saida).resolve()
    if any((p / ".git").exists() for p in (out, *out.parents)):
        sys.exit("Pare: a pasta de saída está dentro de um repositório. Dados de fornecedores não podem ir para lá.")
    with open(args.fornecedores, encoding="utf-8-sig", newline="") as f:
        suppliers = list(csv.DictReader(f))
    matcher = Matcher(suppliers)
    own = {bare_cnpj(c) for c in args.cnpjs_proprios}
    me = {" ".join(words(n)) for n in args.meu_nome}
    facts = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))  # id -> campo -> valor -> [(data, origem)]
    notes = defaultdict(set)
    stats = defaultdict(int)
    doubts, problems = [], []

    def check_name(supplier, label):
        """Avisa quando o nome do WhatsApp não é o do cadastro, para a pessoa confirmar que é a mesma empresa."""
        names = [words(supplier["name"]), words(supplier.get("trading_name") or "")]
        if label and not phone(label) and words(label) not in names:
            notes[supplier["id"]].add(f"Nome no WhatsApp: {label}")

    def add(supplier, field, value, when, source):
        if field == "payment":
            notes[supplier["id"]].add("Há dados de pagamento na conversa: peça pelo link de cadastro e confirme por telefone")
        elif value:
            facts[supplier["id"]][field][value].append((when, source))

    def use_card(card, source, fallback=None):
        supplier, _, tied = matcher.by_name(card["org"], card["name"])
        supplier = supplier or fallback
        if not supplier:
            stats["contatos_ambiguos" if len(tied) > 1 else "contatos_descartados"] += 1
            if len(tied) > 1:
                doubts.append((card["name"] or card["org"], " ou ".join(s["name"] for s in tied[:4])))
            return
        stats["contatos_usados"] += 1
        check_name(supplier, card["name"] or card["org"])
        for p in card["phones"]:
            add(supplier, "phone", phone(p), "", source)
        for e in card["emails"]:
            if EMAIL.fullmatch(e):
                add(supplier, "email", e.lower(), "", source)
        extra = [w for w in words(card["name"]) if w not in LEGAL | GENERIC]
        if set(extra) - {w for w in key_words(supplier["name"]) + key_words(supplier.get("trading_name") or "")}:
            add(supplier, "sales_contact", card["name"], "", source)

    for name in args.contatos:
        for card in load_contacts(Path(name)):
            use_card(card, "contato salvo")

    for name in args.conversas:
        path = Path(name)
        try:
            title, text, cards = load_chat(path)
        except (OSError, ValueError, zipfile.BadZipFile) as error:
            problems.append(f"{path.name}: {error}")
            continue
        messages = parse_chat(text)
        senders = {m[1] for m in messages if m[1]}
        others = {s for s in senders if " ".join(words(s)) not in me}
        if not me:
            named = {s for s in senders if words(s) == words(title) or (phone(s) and phone(s) == phone(title))}
            others = named or set()
        if not messages or not others:
            problems.append(f"{path.name}: não deu para saber quem é o fornecedor. Informe --meu-nome")
            continue
        found = [(when, field, value) for when, who, message in messages if who in others
                 for field, value in find_in_text(message, own)]
        hits = {matcher.by_cnpj[bare_cnpj(v)]["id"]: matcher.by_cnpj[bare_cnpj(v)] for _, f, v in found
                if f == "cnpj" and bare_cnpj(v) in matcher.by_cnpj}
        supplier, _, tied = matcher.by_name(title)
        if not supplier and len(hits) == 1:
            supplier = next(iter(hits.values()))
        if not supplier:
            doubts.append((title, " ou ".join(s["name"] for s in tied[:4]) or "nenhum fornecedor parecido"))
            continue
        stats["conversas_usadas"] += 1
        check_name(supplier, title)
        if len(others) > 1:
            notes[supplier["id"]].add("Conversa em grupo: confira de quem é cada dado")
        source = "conversa"
        if phone(title):
            add(supplier, "phone", phone(title), messages[-1][0], source)
        for who in others:
            if phone(who):
                add(supplier, "phone", phone(who), messages[-1][0], source)
        for when, field, value in found:
            add(supplier, field, value, when, source)
        for card in (c for block in cards for c in parse_vcards(block)):
            use_card(card, "contato enviado na conversa")

    for name in args.tela:
        for item in json.loads(Path(name).read_text(encoding="utf-8")):
            supplier, _, tied = matcher.by_name(str(item.get("conversa", "")))
            field, value = item.get("campo"), clean(str(item.get("valor", "")))
            if supplier:
                check_name(supplier, str(item.get("conversa", "")))
            if not supplier:
                doubts.append((str(item.get("conversa", "")), " ou ".join(s["name"] for s in tied[:4]) or "nenhum fornecedor parecido"))
                continue
            if field == "phone":
                value = phone(value)
            elif field == "cnpj":
                value = show_cnpj(bare_cnpj(value)) if valid_cnpj(value) and bare_cnpj(value) not in own else None
            elif field == "email":
                value = value.lower() if EMAIL.fullmatch(value) else None
            elif field not in LABELS:
                problems.append(f"Campo não aceito na leitura da tela: {field}")
                continue
            add(supplier, field, value, str(item.get("data", "")), "tela do WhatsApp")

    out.mkdir(parents=True, exist_ok=True)
    target = out / "fornecedores-para-conferir.csv"
    rows = 0
    with open(target, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f, delimiter=";")
        writer.writerow(["Aprovar (sim/não)", "Fornecedor", "Pedidos em 90 dias", "Campo", "Valor encontrado", "Certeza",
                         "Origem", "Última data", "Outros valores", "Observação", "id", "campo_sistema"])
        order = sorted(suppliers, key=lambda s: -int(s.get("pedidos_90d") or 0))
        for s in order:
            for field in LABELS:
                options = facts[s["id"]].get(field)
                if not options:
                    continue
                ranked = sorted(options.items(), key=lambda kv: (
                    any("contato" in o for _, o in kv[1]), len(kv[1]), max(w for w, _ in kv[1])), reverse=True)
                value, seen = ranked[0]
                note = []
                current = bare_cnpj(s.get("cnpj"))
                if field == "cnpj" and current:
                    if any(bare_cnpj(v) == current for v in options):
                        continue
                    note.append("Diferente do CNPJ do cadastro")
                renamed = any(n.startswith("Nome no WhatsApp") for n in notes.get(s["id"], ()))
                sure = "alta" if len(ranked) == 1 and field in ("cnpj", "email", "phone") and not note and not renamed else "conferir"
                note += sorted(notes.get(s["id"], ()))
                writer.writerow([safe_cell(c) for c in (
                    "", s["name"], s.get("pedidos_90d") or 0, LABELS[field], value, sure,
                    ", ".join(sorted({o for _, o in seen})), max(w for w, _ in seen),
                    " | ".join(v for v, _ in ranked[1:4]), "; ".join(note), s["id"], field)])
                rows += 1
        for s in order:
            if notes.get(s["id"]) and not facts.get(s["id"]):
                writer.writerow([safe_cell(c) for c in ("", s["name"], s.get("pedidos_90d") or 0, "", "", "conferir", "conversa", "", "",
                                                        "; ".join(sorted(notes[s["id"]])), s["id"], "")])
    with_contact = [s for s in suppliers if facts[s["id"]].get("phone") or facts[s["id"]].get("email")]
    summary = {
        "planilha": str(target), "linhas": rows, "fornecedores_com_contato": len(with_contact),
        "fornecedores_total": len(suppliers), **stats, "duvidas": doubts, "problemas": problems,
        "sem_contato_mais_usados": [s["name"] for s in order if s not in with_contact][:15],
    }
    (out / "resumo.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: (len(v) if isinstance(v, list) else v) for k, v in summary.items()}, ensure_ascii=False, indent=2))
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--fornecedores", required=True)
    parser.add_argument("--saida", required=True)
    for name in ("contatos", "conversas", "tela", "cnpjs-proprios", "meu-nome"):
        parser.add_argument(f"--{name}", nargs="*", default=[])
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    main()
