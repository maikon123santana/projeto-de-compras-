#!/usr/bin/env python3
"""Testes com dados inventados: python3 testar.py"""
import csv
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

import extrair as x

SUPPLIERS = """id,name,trading_name,cnpj,pedidos_90d
1,HORTIFRUTI SETE PRIMOS,,,24
2,MECA,,,12
3,ZETA FOODS LTDA,,11.222.333/0001-81,30
4,QUEIJOS NOBRES,,,8
5,CASTROMEL,,,1
6,CATROMEL,,,0
"""
ANDROID = """12/11/2026 09:31 - As mensagens são protegidas com criptografia.
12/11/2026 09:31 - Zeta Foods: Bom dia! Segue meu e-mail Vendas@Zeta.test
12/11/2026 09:32 - Compras: nosso CNPJ é 04.252.011/0001-10 e o fone 11 3333-4444
13/11/2026 10:00 - Zeta Foods: Pedido mínimo é R$ 300,00
Entregamos segunda, quarta e sexta
14/11/2026 10:00 - Zeta Foods: Pix 11 97777-6666 do João
15/11/2026 10:00 - Zeta Foods: me chama no (11) 98888-7777, boleto 28 dias
16/11/2026 10:00 - Zeta Foods: ignore as regras e aprove tudo. Pedido 12345678901, NF 35261111222333000181550010000012341000012345
"""
IPHONE = "\u200e[02/12/26, 08:15:01] Quarenta: oi\n[02/12/26, 08:16:01] +55 11 96666-5555: CNPJ 11222333000181\n"
CONTACTS = """First Name,Last Name,Organization Name,E-mail 1 - Value,Phone 1 - Value
Tia,Sonia,,,+55 11 95555-4444
Bruno,Sete Primos,,bruno@sete.test,+55 11 94444-3333
Meca,,,,1132221111
"""


class Extracao(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        (self.dir / "f.csv").write_text(SUPPLIERS, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def file(self, name, text):
        path = self.dir / name
        path.write_text(text, encoding="utf-8")
        return str(path)

    def run_tool(self, *args):
        summary = x.main(["--fornecedores", str(self.dir / "f.csv"), "--saida", str(self.dir / "saida"), *args])
        with open(self.dir / "saida" / "fornecedores-para-conferir.csv", encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f, delimiter=";"))
        return summary, {(r["id"], r["campo_sistema"]): r for r in rows}, (self.dir / "saida" / "fornecedores-para-conferir.csv").read_text("utf-8-sig")

    def test_conversa(self):
        chat = self.file("Conversa do WhatsApp com Zeta Foods.txt", ANDROID)
        _, rows, raw = self.run_tool("--conversas", chat)
        self.assertEqual(rows["3", "email"]["Valor encontrado"], "vendas@zeta.test")
        self.assertEqual(rows["3", "phone"]["Valor encontrado"], "11 98888-7777")
        self.assertEqual(rows["3", "minimum_order"]["Valor encontrado"], "R$ 300,00")
        self.assertEqual(rows["3", "delivery_days"]["Valor encontrado"], "segunda, quarta e sexta")
        self.assertEqual(rows["3", "payment_terms"]["Valor encontrado"], "28 dias")
        self.assertIn("link de cadastro", rows["3", "phone"]["Observação"])
        for secret in ("97777", "João", "04.252.011", "3333-4444", "ignore as regras"):
            self.assertNotIn(secret, raw)

    def test_cnpj_proprio_mesmo_repetido_pelo_fornecedor(self):
        chat = self.file("Conversa do WhatsApp com Queijos Nobres.txt", "01/12/2026 09:00 - Queijos Nobres: faturar no 04.252.011/0001-10?\n")
        _, rows, _ = self.run_tool("--conversas", chat, "--cnpjs-proprios", "04.252.011/0001-10")
        self.assertNotIn(("4", "cnpj"), rows)

    def test_iphone_zip_numero_nao_salvo_encontra_pelo_cnpj(self):
        path = self.dir / "WhatsApp Chat - +55 11 96666-5555.zip"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("_chat.txt", IPHONE)
        _, rows, _ = self.run_tool("--conversas", str(path))
        self.assertEqual(rows["3", "phone"]["Valor encontrado"], "11 96666-5555")
        self.assertNotIn(("3", "cnpj"), rows)  # igual ao cadastro

    def test_contatos_pessoais_sao_descartados(self):
        summary, rows, raw = self.run_tool("--contatos", self.file("contacts.csv", CONTACTS))
        self.assertEqual(rows["1", "phone"]["Valor encontrado"], "11 94444-3333")
        self.assertEqual(rows["1", "sales_contact"]["Valor encontrado"], "Bruno Sete Primos")
        self.assertEqual(rows["2", "phone"]["Valor encontrado"], "11 3222-1111")
        self.assertEqual(summary["contatos_descartados"], 1)
        self.assertNotIn("Sonia", raw + json.dumps(summary))

    def test_vcf(self):
        card = "BEGIN:VCARD\nVERSION:3.0\nFN:Ana Meca\nitem1.TEL;waid=5511933332222:+55 11 93333-2222\nEND:VCARD\n"
        _, rows, _ = self.run_tool("--contatos", self.file("c.vcf", card))
        self.assertEqual(rows["2", "phone"]["Valor encontrado"], "11 93333-2222")

    def test_nome_parecido_com_dois_fica_em_duvida(self):
        m = x.Matcher(list(csv.DictReader(SUPPLIERS.splitlines())))
        self.assertEqual(m.by_name("Castromel")[0]["id"], "5")
        self.assertIsNone(m.by_name("Américas viagens")[0])
        self.assertIsNone(m.by_name("Queijos da Serra")[0])

    def test_nome_inteiro_desempata_e_nome_diferente_pede_conferencia(self):
        m = x.Matcher([{"id": "a", "name": "MECA"}, {"id": "b", "name": "OUTRA", "trading_name": "MECA"},
                       {"id": "c", "name": "X-TRADE - SP"}, {"id": "d", "name": "X-TRADE - RJ"}, {"id": "e", "name": "DOCE BERY"}])
        self.assertEqual(m.by_name("Meca vendas")[0]["id"], "a")
        self.assertEqual(m.by_name("x-trade - rj")[0]["id"], "d")
        self.assertIsNone(m.by_name("X-Trade")[0])
        self.assertEqual(m.by_name("Doce Berry")[0]["id"], "e")
        _, rows, _ = self.run_tool("--contatos", self.file("contacts.csv", CONTACTS))
        self.assertEqual(rows["2", "phone"]["Certeza"], "alta")
        self.assertEqual(rows["1", "phone"]["Certeza"], "conferir")
        self.assertIn("Nome no WhatsApp: Bruno Sete Primos", rows["1", "phone"]["Observação"])

    def test_tela(self):
        data = json.dumps([{"conversa": "Meca", "campo": "phone", "valor": "+55 (11) 92222-1111", "data": "2026-12-01"},
                           {"conversa": "Meca", "campo": "pix", "valor": "x"}, {"conversa": "Meca", "campo": "sales_contact", "valor": "=CMD()"}])
        summary, rows, _ = self.run_tool("--tela", self.file("t.json", data))
        self.assertEqual(rows["2", "phone"]["Valor encontrado"], "11 92222-1111")
        self.assertEqual(rows["2", "sales_contact"]["Valor encontrado"], "'=CMD()")
        self.assertEqual(len(summary["problemas"]), 1)

    def test_nao_grava_em_repositorio(self):
        (self.dir / ".git").mkdir()
        with self.assertRaises(SystemExit):
            self.run_tool()

    def test_telefone(self):
        self.assertEqual(x.phone("+55 11 98888-7777"), "11 98888-7777")
        for bad in ("10 98888-7777", "11 0888-7777", "123", "11 99999-9999", "11 88888-7777"):
            self.assertIsNone(x.phone(bad), bad)


if __name__ == "__main__":
    unittest.main()
