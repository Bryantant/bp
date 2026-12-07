"""Read ND6 export files and turn their lines into ERP quantities and prices.

ND6 (NexSoft Distribution Management System) is the distributor system Nestle makes BP use. Its Common Interface
exports are the only source used here (HT-238, spec bp-dev/spec/2026-11-29-import-nd6-prototype.md):

- the transaction exports (Faktur Penjualan, Pembelian, Retur Penjualan, ...): UTF-8, sometimes with a BOM, CRLF or
  "^" between records, "|" between columns, a header record "ND6TRAN|<kind>|attribute|<column>..." and data records
  "ND6TRAN|<kind>|value|...";
- Export Stock Akhir: a plain comma CSV whose header starts with DISTRIBUTOR: stock per product and warehouse on a
  date, with name, units and how many PCS each unit holds, but only for products that have stock that day;
- the product master export (Manajer Aplikasi > MASTER > PRODUCT > Export, file nd6-product.txt): the same "|" layout
  as the transaction exports with prefix ND6DATA and kind "productmaster", one record per product in ND6 (5,433 for BP
  on 2026-11-30, active and discontinued), with its units (uom1..uom4, uom4 the smallest) and conversionNto4 = how
  many uom4 one uomN holds. This is the source for Items (Bry, 2026-11-30: the most complete file, not the export
  menu, decides).

Everything in this module is pure (no database), so the arithmetic is unit tested on its own.

Facts the rules below rest on, all checked on BP's November 2026 files:
- quantities are always in the smallest unit (PCS); prices are per case (UOM1);
- ISIUOMn is the number of PCS in UOMn (CS = ISIUOM1 PCS, DSP = ISIUOM2 PCS);
- sales discounts are lineDiscount2 then lineDiscount3, both percent, applied one after the other;
- in purchases lineDiscount1 is a rupiah amount for the whole line, not a percent;
- a sales line with qtySold 0 carries no goods (164 such lines in Nov, always next to real lines) and is skipped.
"""

import csv
import io
from datetime import date

ND6_UOM_MAP = {"CS": "CTN", "DSP": "DSP", "PCS": "PCS"}
STOCK_UOM = "PCS"
CASE_UOM = "CTN"

SALES_REQUIRED = (
	"invoiceNumber",
	"invoiceDate",
	"soldtoCustomerID",
	"productCode",
	"qtySold",
	"sellingPrice",
)
PURCHASE_REQUIRED = ("documentNumber", "documentDate", "productCode", "qtyPurchase", "buyingPrice")
STOCK_REQUIRED = ("DATE", "PRODUCT_CODE", "PRODUCT_NAME", "TOTALSTOCK_IN_PCS", "UOM1", "ISIUOM1")
RETURN_REQUIRED = (
	"salesreturnNumber",
	"salesreturnDate",
	"soldtoCustomerID",
	"invoiceNumber",
	"productCode",
	"qtyReturn",
	"sellingPrice",
)
MASTER_REQUIRED = ("productCode", "productName", "uom1", "uom4", "conversion1to4", "productStatus")

KIND_REQUIRED = {
	"salesinvoice": SALES_REQUIRED,
	"purchase": PURCHASE_REQUIRED,
	"stock": STOCK_REQUIRED,
	"productmaster": MASTER_REQUIRED,
	"salesreturn": RETURN_REQUIRED,
}
RECORD_PREFIXES = ("ND6TRAN", "ND6DATA")


class ND6FileError(ValueError):
	"""The file is not an ND6 export this tool understands."""


def num(value):
	"""Number from an ND6 cell; blank is 0."""
	text = str(value or "").strip()
	return float(text) if text else 0.0


def decode(content):
	if isinstance(content, bytes):
		content = content.decode("utf-8-sig")
	return content.lstrip("﻿")


def read_export(content):
	"""Return (kind, rows) for an ND6 export: kind is the record kind ("salesinvoice", "purchase", "productmaster",
	...) or "stock".

	rows is a list of dicts keyed by the file's own column names.
	"""
	text = decode(content)
	if not text.strip():
		raise ND6FileError("File kosong.")
	if text.startswith(RECORD_PREFIXES):
		kind, rows = _read_nd6tran(text)
	elif text.startswith("DISTRIBUTOR,"):
		kind, rows = "stock", _read_stock_csv(text)
	else:
		raise ND6FileError("Bukan file export ND6: baris pertama harus ND6TRAN|..., ND6DATA|... atau DISTRIBUTOR,...")
	required = KIND_REQUIRED.get(kind)
	if required and rows:
		missing = [c for c in required if c not in rows[0]]
		if missing:
			raise ND6FileError("Kolom tidak ada di file: " + ", ".join(missing))
	return kind, rows


def _records(text):
	text = text.replace("\r\n", "\n").replace("\r", "\n")
	if "^" in text and text.count("^") >= text.count("\n"):
		text = text.replace("^", "\n")
	return [line for line in text.split("\n") if line.strip()]


def _read_nd6tran(text):
	lines = _records(text)
	header = lines[0].split("|")
	if len(header) < 4 or header[2] != "attribute":
		raise ND6FileError("Baris judul ND6TRAN/ND6DATA tidak ditemukan.")
	prefix, kind = header[0], header[1]
	rows = []
	for line in lines[1:]:
		cells = line.split("|")
		if cells[0] != prefix or len(cells) < 3 or cells[2] != "value":
			continue
		rows.append({h: (cells[i].strip() if i < len(cells) else "") for i, h in enumerate(header) if h})
	return kind, rows


def _read_stock_csv(text):
	reader = csv.DictReader(io.StringIO("\n".join(_records(text))))
	return [{k: (v or "").strip() for k, v in row.items() if k} for row in reader]


def stock_date(text):
	"""Date of an Export Stock Akhir row (DD-MM-YYYY)."""
	day, month, year = (int(p) for p in text.split("-"))
	return date(year, month, day)


# ---------------------------------------------------------------- product master (Export Stock Akhir)


def products_from_stock(rows):
	"""One product per PRODUCT_CODE: name, units with their PCS content, stock in PCS summed over ND6 warehouses,
	buying price per case.
	"""
	products = {}
	for row in rows:
		code = row["PRODUCT_CODE"]
		product = products.get(code)
		if not product:
			product = products[code] = {
				"code": code,
				"name": " ".join(row["PRODUCT_NAME"].split()),
				"group": row.get("PGLEVEL1", ""),
				"uoms": product_uoms(row),
				"case_factor": num(row["ISIUOM1"]),
				"buying_price": num(row.get("BUYING_PRICE")),
				"qty_pcs": 0.0,
				"date": stock_date(row["DATE"]),
			}
		product["qty_pcs"] += num(row["TOTALSTOCK_IN_PCS"])
		if not product["buying_price"]:
			product["buying_price"] = num(row.get("BUYING_PRICE"))
	return products


def product_uoms(row):
	"""[(erp_uom, pcs_per_unit)] for an Export Stock Akhir row, stock UOM first, no duplicates."""
	uoms = [(STOCK_UOM, 1.0)]
	for n in (1, 2, 3):
		erp_uom = ND6_UOM_MAP.get(row.get(f"UOM{n}", ""))
		factor = num(row.get(f"ISIUOM{n}"))
		if erp_uom and erp_uom != STOCK_UOM and factor > 1 and erp_uom not in dict(uoms):
			uoms.append((erp_uom, factor))
	return uoms


def products_from_master(rows):
	"""One product per productCode from the ND6 product master export: name, group, status, units with their PCS
	content, buying price per uom1, and the reasons it cannot become an Item as it is (problems, empty when fine).
	"""
	products = {}
	for row in rows:
		code = row["productCode"]
		uoms, problems = master_uoms(row)
		products[code] = {
			"code": code,
			"name": " ".join(row["productName"].split()),
			"description": " ".join((row.get("productDescription") or row["productName"]).split()),
			"group": row.get("pgLevel1ID", ""),
			"status": row.get("productStatus", ""),
			"uoms": uoms,
			# ND6 prices are per uom1: for BP's goods uom1 is CS (or PCS for single pieces)
			"case_factor": num(row.get("conversion1to4")) or 1.0,
			"buying_price": num(row.get("buyingPriceUom1")),
			"problems": problems,
		}
	return products


def master_uoms(row):
	"""([(erp_uom, pcs_per_unit)], problems) for a product master row, stock UOM first.

	uom4 is the smallest unit and must be PCS; uom1..uom3 holding one uom4 are fillers (PCS/PCS/PCS) and are skipped.
	"""
	problems = []
	if row.get("uom4") != STOCK_UOM:
		problems.append(f"satuan terkecil {row.get('uom4') or '(kosong)'}, bukan PCS")
	if num(row.get("conversion1to4")) > 1 and row.get("uom1") != "CS":
		problems.append(f"satuan harga (uom1) {row.get('uom1')}, bukan CS")
	uoms = [(STOCK_UOM, 1.0)]
	for n in (1, 2, 3):
		nd6_uom = row.get(f"uom{n}", "")
		factor = num(row.get(f"conversion{n}to4"))
		if not nd6_uom or factor <= 1:
			continue
		erp_uom = ND6_UOM_MAP.get(nd6_uom)
		if not erp_uom:
			problems.append(f"satuan {nd6_uom} belum dipetakan")
		elif erp_uom not in dict(uoms):
			uoms.append((erp_uom, factor))
	return uoms, problems


# ---------------------------------------------------------------- lines


def choose_uom(qty_pcs, case_factor):
	"""(uom, qty, conversion_factor): whole cases go in CTN, anything else in PCS.

	Prices are per case in ND6; a per-PCS price has to be rounded to 2 decimals and that rounding, multiplied by
	thousands of PCS, gave up to Rp 30 per invoice. In CTN the price stays exact (Nov: 217 of 263 invoices exact).
	"""
	if case_factor and case_factor > 1 and qty_pcs % case_factor == 0:
		return CASE_UOM, qty_pcs / case_factor, case_factor
	return STOCK_UOM, qty_pcs, 1.0


def unsupported_sales(row):
	"""Reasons a sales line cannot be imported as is (fields that were always 0 in BP's data)."""
	reasons = []
	for field in ("lineDiscount1", "lineDiscount5", "discount1", "discount2", "discount3"):
		if num(row.get(field)):
			reasons.append(f"{field} terisi")
	for field in ("tax1", "tax2", "tax3"):
		if num(row.get(field)):
			reasons.append(f"{field} (pajak) terisi")
	if num(row.get("adjustmentAmount")):
		reasons.append("adjustmentAmount terisi")
	if num(row.get("qtyFreeGood")):
		reasons.append("barang bonus (qtyFreeGood)")
	return reasons


def sales_line(row, case_factor):
	"""ERP line for one ND6 sales line, or None when it carries no goods.

	Returns uom, qty, conversion_factor, price_list_rate, the cascading discount fields (see line_discounts), the rate
	the bp cascading discount will compute, the ERP amount and the amount ND6 itself computes.
	"""
	qty_pcs = num(row["qtySold"])
	if not qty_pcs:
		return None
	uom, qty, factor = choose_uom(qty_pcs, case_factor)
	price_case = num(row["sellingPrice"])
	price_list_rate = round2(price_case * factor / case_factor) if case_factor else price_case
	gross_nd_amount = qty_pcs / case_factor * price_case if case_factor else 0
	return priced_line(row, uom, qty, factor, price_list_rate, gross_nd_amount)


def return_line(row, case_factor):
	"""ERP line for one ND6 sales return line (Export Retur Penjualan), always in PCS, or None when it carries no goods.

	Same price and discounts as a sales line (sellingPrice per case, lineDiscount2, 3 and 4 percent). PCS keeps the
	return rate at or under the rate of the invoice it returns, which ERPNext checks.
	"""
	qty_pcs = num(row["qtyReturn"])
	if not qty_pcs:
		return None
	price_case = num(row["sellingPrice"])
	price_list_rate = round2(price_case / case_factor) if case_factor else price_case
	return priced_line(
		row, STOCK_UOM, qty_pcs, 1.0, price_list_rate, qty_pcs / case_factor * price_case if case_factor else 0
	)


def line_discounts(row):
	"""ND6 line discounts 2, 3 and 4 in percent, applied one after the other.

	lineDiscount2 and lineDiscount3 go to Discount 1 % and Discount 2 % of the bp cascading discount. That discount
	has no third percent, so lineDiscount4 (first seen 7 Dec 2026, I261200207: 15, 2.5, 4.78) goes to Discount 2
	Amount: the rupiah per unit that the percent takes off the rate left after the first two steps, which is the
	same step the bp cascading discount runs last.
	"""
	return num(row.get("lineDiscount2")), num(row.get("lineDiscount3")), num(row.get("lineDiscount4"))


def priced_line(row, uom, qty, factor, price_list_rate, gross_nd_amount):
	"""Shared tail of sales_line and return_line: discounts, rate, ERP amount and ND6 amount for one line."""
	d1, d2, d3 = line_discounts(row)
	rate, discount2_amount = cascade(price_list_rate, d1, d2, d3)
	return {
		"uom": uom,
		"qty": qty,
		"conversion_factor": factor,
		"price_list_rate": price_list_rate,
		"discount1_percentage": d1,
		"discount2_percentage": d2,
		"discount2_amount": discount2_amount,
		"rate": rate,
		"amount": round2(qty * rate),
		"nd_amount": gross_nd_amount * (1 - d1 / 100) * (1 - d2 / 100) * (1 - d3 / 100),
		"max_rounding": max_rounding(qty, steps=2 if d3 else 1),
	}


def unsupported_purchase(row):
	reasons = []
	for field in ("lineDiscount2", "lineDiscount3", "lineDiscount4", "lineDiscount5"):
		if num(row.get(field)):
			reasons.append(f"{field} terisi")
	for field in ("discount1Percentage", "discount2Percentage", "discount3Percentage"):
		if num(row.get(field)):
			reasons.append(f"{field} terisi")
	for field in ("tax1Percentage", "tax2Percentage", "tax3Percentage"):
		if num(row.get(field)):
			reasons.append(f"{field} (pajak) terisi")
	for n in (1, 2, 3):
		for when in ("Before", "After"):
			if num(row.get(f"otherCost{when}TaxAmount{n}")):
				reasons.append(f"otherCost{when}TaxAmount{n} terisi")
	if num(row.get("qtyFreeGood")):
		reasons.append("barang bonus (qtyFreeGood)")
	return reasons


def purchase_line(row, case_factor):
	"""ERP line for one ND6 purchase line: buyingPrice per case less lineDiscount1 (rupiah for the whole line)."""
	qty_pcs = num(row["qtyPurchase"])
	if not qty_pcs:
		return None
	uom, qty, factor = choose_uom(qty_pcs, case_factor)
	price_case = num(row["buyingPrice"])
	nd_amount = (qty_pcs / case_factor * price_case if case_factor else 0) - num(row.get("lineDiscount1"))
	rate = round2(nd_amount / qty) if qty else 0
	return {
		"uom": uom,
		"qty": qty,
		"conversion_factor": factor,
		"rate": rate,
		"amount": round2(qty * rate),
		"nd_amount": nd_amount,
		"max_rounding": max_rounding(qty),
	}


def max_rounding(qty, steps=1):
	"""Largest difference rounding the rate to 2 decimals can make on a line (half a cent per unit, plus the
	rounding of the amount itself). A document whose ERP total is off ND6 by no more than the sum of these is off
	only by rounding (Nov GRN261100249: 25 lines, Rp 2.74). `steps` counts the rounded discount amounts per unit
	beyond the first: a third ND6 discount adds one more half cent per unit.
	"""
	return abs(qty) * 0.005 * steps + 0.005


def cascade(price_list_rate, discount1_percentage, discount2_percentage, discount3_percentage=0):
	"""(rate, Discount 2 Amount) after Discount 1 %, Discount 2 % and a third percent, each step rounded to 2 decimals.

	The same steps as bp.utils.cascading_discount.calculate_cascading_discount (which the Sales Invoice runs on
	save), repeated here without frappe so the estimate can be checked before any document exists. The third percent
	becomes Discount 2 Amount, the rupiah it takes off the rate left after Discount 2 % (0 when there is none).
	"""
	price = round2(price_list_rate * (1 - discount1_percentage / 100))
	price = round2(price * (1 - discount2_percentage / 100))
	amount = round2(price * discount3_percentage / 100)
	return round2(max(price - amount, 0)), amount


def round2(value):
	"""Half-even to 2 decimals, the rounding BP's site uses (System Settings: Banker's Rounding)."""
	from decimal import ROUND_HALF_EVEN, Decimal

	return float(Decimal(repr(float(value))).quantize(Decimal("0.01"), ROUND_HALF_EVEN))


def group_by(rows, field):
	"""{value: [rows]} keeping file order."""
	groups = {}
	for row in rows:
		groups.setdefault(row[field], []).append(row)
	return groups

