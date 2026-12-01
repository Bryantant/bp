# Copyright (c) 2026, Hicom System and contributors
# For license information, please see license.txt

"""ND6 Stock Control: ND6 stock (Export Stock Akhir) next to ERP stock in the Nestle warehouse, per product (HT-238).

ND6 is the stock truth for Nestle goods. ERP stock is taken at the end of the file's date (23:59:59), over the one
Nestle warehouse of BP Settings; the ND6 file adds up all its own warehouses. Nothing is created or changed: each
check is kept as a record, so earlier checks stay readable. Every save re-reads the file.

Known causes of a difference (Nov 2026 test): returns not imported, ND6 invoices left out on purpose, and ND6 moving
stock on delivery while ERP posts on the invoice date.
"""

import frappe
from frappe.model.document import Document
from frappe.utils import flt

from bp.utils import nd6
from bp.utils.nd6_site import STOCK_TIME, item_map, read_file, require, settings, stock_date_of


class ND6StockControl(Document):
	def validate(self):
		if self.file:
			self.analyse()

	def analyse(self):
		from erpnext.stock.utils import get_stock_balance

		cfg = settings()
		require(cfg, "warehouse", "item_group")
		products = nd6.products_from_stock(read_file(self.file, "stock", "ND6 Stock Control"))
		self.stock_date = stock_date_of(products)
		self.warehouse = cfg.warehouse
		items = item_map(products)
		self.set("rows", [])

		def add(code, item_code, name, nd_qty, message=None):
			erp_qty = flt(get_stock_balance(item_code, cfg.warehouse, self.stock_date, STOCK_TIME)) if item_code else 0
			diff = erp_qty - flt(nd_qty)
			self.append("rows", dict(status="Cocok" if abs(diff) < 1e-6 else "Selisih", product_code=code,
				item=item_code, item_name=name, nd_qty=nd_qty, erp_qty=erp_qty, difference=diff, message=message))

		seen = set()
		for code, p in products.items():
			item = items.get(code)
			if item:
				seen.add(item.item_code)
			add(code, item.item_code if item else None, p["name"][:140], p["qty_pcs"],
				None if item else "Produk belum ada di Hicom")
		for item_code, code, name in frappe.db.sql(
			"select name, custom_external_item_code, item_name from tabItem where item_group=%s and is_stock_item=1",
			cfg.item_group,
		):
			if item_code in seen:
				continue
			if flt(get_stock_balance(item_code, cfg.warehouse, self.stock_date, STOCK_TIME)):
				add(code, item_code, name, 0, "Ada stok di Hicom, tidak ada di file ND6")
		self.rows.sort(key=lambda r: (r.status != "Selisih", -abs(flt(r.difference))))
		for i, r in enumerate(self.rows, 1):
			r.idx = i
		self.total_match = sum(1 for r in self.rows if r.status == "Cocok")
		self.total_diff = len(self.rows) - self.total_match
