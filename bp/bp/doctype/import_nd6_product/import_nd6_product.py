# Copyright (c) 2026, Hicom System and contributors
# For license information, please see license.txt

"""Import ND6 Product: creates the Nestle Items BP uses, from ND6's own product master (HT-238).

Source (Bry, 2026-11-30: the most complete file decides, not the export menu): the product master export of ND6,
Manajer Aplikasi > MASTER > PRODUCT > Export (nd6-product.txt), which holds every ND6 product with its units and how
many PCS each holds. Only products in use become Items (Bry, 2026-11-30): the ones in the attached Export Stock Akhir,
Export Faktur Penjualan or Export Pembelian, plus any code typed in Kode Produk Tambahan.

A product is matched on Item.custom_external_item_code. Every save re-reads the files and rebuilds the rows; Submit
creates the Items still marked Baru. Items are ordinary stock items: no negative stock (Bry, 2026-11-30).
"""

import re

import frappe
from frappe import _
from frappe.model.document import Document

from bp.utils import nd6
from bp.utils.nd6_site import company, item_map, read_file, require, settings, stock_date_of, uom_text

USAGE_FILES = (
	# field, ND6 kind, code column, label in the row message
	("stock_file", "stock", "PRODUCT_CODE", "stok"),
	("sales_file", "salesinvoice", "productCode", "penjualan"),
	("purchase_file", "purchase", "productCode", "pembelian"),
)


class ImportND6Product(Document):
	def validate(self):
		if self._action in ("save", "submit") and self.file:
			self.analyse()

	def before_submit(self):
		held = [r for r in self.rows if r.status == "Ditahan"]
		if held:
			frappe.throw(
				_("{0} produk Ditahan, perbaiki dulu:<br>{1}").format(
					len(held), "<br>".join(f"{r.product_code}: {r.message}" for r in held[:30])
				)
			)
		if not any(r.status == "Baru" for r in self.rows):
			frappe.throw(_("Semua produk yang dipakai sudah ada di Hicom."))

	def on_submit(self):
		created = create_items(self)
		self.db_set("job_status", f"Selesai: {created} item dibuat")

	def master(self):
		return nd6.products_from_master(read_file(self.file, "productmaster", "Import ND6 Product (perlu File Master Produk ND6)"))

	def used_codes(self):
		"""{code: [where it is used]} from the usage files and the typed codes; stock quantities on the side."""
		used, stock = {}, {}
		self.stock_date = None
		for field, kind, column, label in USAGE_FILES:
			if not self.get(field):
				continue
			rows = read_file(self.get(field), kind, f"{self.meta.get_label(field)} di Import ND6 Product")
			if kind == "stock":
				products = nd6.products_from_stock(rows)
				self.stock_date = stock_date_of(products)
				stock = {c: p["qty_pcs"] for c, p in products.items()}
			for row in rows:
				code = (row.get(column) or "").strip()
				if code and label not in used.setdefault(code, []):
					used[code].append(label)
		for code in re.split(r"[\s,;]+", self.extra_codes or ""):
			if code and "kode tambahan" not in used.setdefault(code, []):
				used[code].append("kode tambahan")
		return used, stock

	def analyse(self):
		cfg = settings()
		require(cfg, "warehouse", "item_group")
		used, stock = self.used_codes()
		if not used:
			frappe.throw(_("Lampirkan minimal satu file pemakaian (Stock Akhir, Faktur Penjualan atau Pembelian) "
				"atau isi Kode Produk Tambahan."))
		master = self.master()
		items = item_map(used)
		self.set("rows", [])
		for code in sorted(used):
			p = master.get(code)
			row = dict(product_code=code, qty_pcs=stock.get(code))
			notes = ["dipakai di " + ", ".join(used[code])]
			if not p:
				row.update(status="Ditahan", message="Tidak ada di master produk ND6")
				self.append("rows", row)
				continue
			row.update(product_name=p["name"][:140], product_group=p["group"], uoms=uom_text(p["uoms"]))
			if p["status"] != "A":
				notes.append(f"status ND6 {p['status']} (bukan aktif)")
			item = items.get(code)
			if p["problems"]:
				row.update(status="Ditahan", message="; ".join(p["problems"] + notes))
			elif item:
				row["item"] = item.item_code
				if abs(item.case_factor - p["case_factor"]) > 1e-9:
					row.update(status="Ditahan",
						message=f"Isi karton berbeda: Hicom {item.case_factor:g}, ND6 {p['case_factor']:g}")
				else:
					row.update(status="Sudah ada", message="; ".join(notes))
			else:
				row.update(status="Baru", message="; ".join(notes))
			self.append("rows", row)
		self.total_products = len(self.rows)
		self.total_new = sum(1 for r in self.rows if r.status == "Baru")


def create_items(batch):
	cfg = settings()
	master = batch.master()
	comp = company()
	new_rows = [r for r in batch.rows if r.status == "Baru"]
	for row in new_rows:
		p = master[row.product_code]
		item = frappe.get_doc(
			{
				"doctype": "Item",
				"item_name": p["name"][:140],
				"description": p["description"],
				"item_group": cfg.item_group,
				"stock_uom": nd6.STOCK_UOM,
				"is_stock_item": 1,
				"include_item_in_manufacturing": 0,
				"custom_external_item_code": p["code"],
				# a starting figure only (ND6's gross buying price per PCS); the stock value comes from the opening
				# Stock Reconciliation and the purchases
				"valuation_rate": p["buying_price"] / p["case_factor"] if p["case_factor"] else 0,
				"uoms": [{"uom": u, "conversion_factor": f} for u, f in p["uoms"]],
				"item_defaults": [{"company": comp, "default_warehouse": cfg.warehouse}],
			}
		)
		item.insert(ignore_permissions=True)  # the batch's own permission is the gate
		frappe.db.set_value("Import ND6 Product Item", row.name, {"item": item.name, "status": "Sudah ada"},
			update_modified=False)
	return len(new_rows)
