"""Site lookups shared by the three ND6 tools (HT-238): Import ND6 (Pembelian, Penjualan), Import ND6 Product and
ND6 Stock Control. The pure file reading and arithmetic is in bp.utils.nd6.
"""

import frappe
from frappe import _
from frappe.utils import flt, getdate

from bp.utils import nd6

STOCK_TIME = "23:59:59"  # an ND6 stock export is the stock at the end of its day


def settings():
	s = frappe.get_cached_doc("BP Settings")
	return frappe._dict(
		cutover=getdate(s.get("nd6_cutover_date")) if s.get("nd6_cutover_date") else None,
		warehouse=s.get("nd6_warehouse"),
		supplier=s.get("nd6_supplier"),
		item_group=s.get("nd6_item_group"),
		price_list=s.get("nd6_price_list"),
		tolerance=flt(s.get("nd6_tolerance")) or 2,
		income_account=s.get("nd6_income_account"),
	)


def require(cfg, *keys):
	"""Throw when one of the named BP Settings values is empty."""
	labels = {
		"warehouse": "Gudang Nestle",
		"item_group": "Item Group Nestle",
		"supplier": "Supplier Nestle",
		"price_list": "Selling Price List ND6",
		"cutover": "ND6 Cut-over Date",
	}
	missing = [labels[k] for k in keys if not cfg.get(k)]
	if missing:
		frappe.throw(_("Isi dulu di BP Settings: {0}").format(", ".join(missing)))


def read_file(file_url, expected_kind, label):
	"""Rows of an attached ND6 export, refusing a file of another kind."""
	file_doc = frappe.get_doc("File", {"file_url": file_url})
	kind, rows = nd6.read_export(file_doc.get_content())
	if kind != expected_kind:
		frappe.throw(_("File ini export '{0}', bukan untuk {1}.").format(kind, label))
	return rows


def item_map(codes):
	"""{ND6 product code: item_code, case_factor (PCS in a CTN)} for the items carrying that code."""
	codes = [c for c in codes if c]
	if not codes:
		return {}
	rows = frappe.db.sql(
		"""select i.name, i.item_name, i.custom_external_item_code,
			(select u.conversion_factor from `tabUOM Conversion Detail` u
				where u.parent = i.name and u.parenttype = 'Item' and u.uom = %(ctn)s limit 1) as case_factor
		from tabItem i where i.custom_external_item_code in %(codes)s and i.disabled = 0""",
		{"codes": codes, "ctn": nd6.CASE_UOM},
		as_dict=True,
	)
	return {
		# an item sold only in PCS (ND6 ISIUOM1 = 1) has no CTN row: its case is one piece
		r.custom_external_item_code: frappe._dict(item_code=r.name, item_name=r.item_name, case_factor=flt(r.case_factor) or 1.0)
		for r in rows
	}


def salesman_map(codes):
	codes = [c for c in codes if c]
	if not codes or not frappe.db.has_column("Sales Person", "custom_nd_salesman_code"):
		return {}
	return {
		r.custom_nd_salesman_code: r.name
		for r in frappe.get_all(
			"Sales Person",
			filters={"custom_nd_salesman_code": ["in", codes], "enabled": 1, "is_group": 0},
			fields=["name", "custom_nd_salesman_code"],
		)
	}


def uom_text(uoms):
	return ", ".join(f"{u} = {f:g} PCS" for u, f in uoms if u != nd6.STOCK_UOM)


def company():
	return frappe.defaults.get_global_default("company") or frappe.get_all("Company", pluck="name", limit=1)[0]


def stock_date_of(products):
	return next(iter(products.values()))["date"] if products else None
