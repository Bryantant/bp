# Copyright (c) 2026, BP and contributors
# For license information, please see license.txt

"""Server methods for the Inquiry desk page.

Item-level inquiry tool with four tabs (Balance, Sales, Purchase, Price List).
Each whitelisted method takes a single JSON ``filters`` argument and returns a
uniform ``{"columns": [...], "data": [...]}`` payload so the client can render
dynamic columns (warehouses, price lists) generically.

Every tab shows one company: the Company filter, or the user's default company. Users with
a User Permission on Company cannot pick another one; one on Territory limits the Sales tab.
A User Permission on Warehouse limits the warehouse columns and the stock totals; HPP stays the
average of the whole company. Items with "Restrict to Companies" show only for their Allowed
Companies. A user limited to some warehouses of the company sees only the items of that branch,
unless "Show All Items" is ticked (see _branch_scope). The Sales and Purchase tabs list the
invoices of the company itself, so they need no such filter. The payload also has ``company``, so
the page can show which company a blank filter gave.

Column objects are ``{"label", "fieldname", "fieldtype"}``; every row in
``data`` is a dict keyed by ``fieldname``. Sales and Purchase rows also carry
``party_name`` and ``remarks`` (no column): the page shows them below the table
for the selected row, like the old program.
"""

import re

import frappe
from erpnext.stock.doctype.company_restriction.company_restriction import get_blocked_masters
from frappe import _
from frappe.desk.search import search_link
from frappe.utils import add_months, cint, flt, getdate, nowdate

from bp.utils.user_scope import allowed_docs, resolve_company

# Rows returned for the unbounded history tabs, as a safety net.
HISTORY_LIMIT = 1000

# Items scanned for the Balance / Price List pivots when filters are broad, as a safety net.
ITEM_LIMIT = 10000


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------
def _parse_filters(filters):
	if isinstance(filters, str):
		filters = frappe.parse_json(filters) or {}
	return filters or {}


def _as_list(value):
	"""Normalize a filter value to a list (MultiSelectList sends lists, links send scalars)."""
	if not value:
		return []
	if isinstance(value, (list, tuple)):
		return [v for v in value if v]
	return [value]


def _clean_remarks(rows):
	"""Blank the placeholder ERPNext writes into an invoice without remarks."""
	placeholders = {"No Remarks", _("No Remarks")}
	for row in rows:
		if (row.get("remarks") or "").strip() in placeholders:
			row["remarks"] = None
	return rows


def _item_groups_with_descendants(item_groups):
	"""Return the selected item groups plus all of their descendants (nested set).

	Accepts a single group name or a list. Returns ``None`` when nothing is selected.
	"""
	groups = _as_list(item_groups)
	if not groups:
		return None
	names = set()
	for group in groups:
		bounds = frappe.db.get_value("Item Group", group, ["lft", "rgt"])
		if not bounds:
			continue
		lft, rgt = bounds
		names.update(
			frappe.db.sql_list(
				"""select name from `tabItem Group` where lft >= %s and rgt <= %s""",
				(lft, rgt),
			)
		)
	return list(names) or None


def _leaf_warehouses(company):
	"""Non-group, enabled warehouses of the company the user may see, ordered for stable columns.

	A User Permission on a group warehouse counts for the warehouses below it.
	"""
	filters = {"company": company, "is_group": 0, "disabled": 0}
	allowed = allowed_docs("Warehouse", "Bin")
	if allowed:
		filters["name"] = ("in", allowed)
	return frappe.get_all("Warehouse", filters=filters, order_by="name", pluck="name")


def _branch_scope(company):
	"""What makes an item one of the user's branch, or None when the user sees the whole company.

	Branches share a company, so Restrict to Companies can't tell them apart. An item belongs to
	the branch when it has a stock row in a warehouse the user may see, or an old code of that
	branch: Item.custom_kode_lama holds "PREFIX:code, PREFIX:code" and the branch's warehouses are
	named "PREFIX-...". Without any old code for those warehouses there is nothing to go by: no limit.
	"""
	if not allowed_docs("Warehouse", "Bin") or not frappe.db.has_column("Item", "custom_kode_lama"):
		return None
	warehouses = _leaf_warehouses(company)
	total = frappe.db.count("Warehouse", {"company": company, "is_group": 0, "disabled": 0})
	prefixes = sorted({m.group(1) for w in warehouses if (m := re.match(r"([A-Z0-9]+)-", w))})
	if not prefixes or len(warehouses) == total:
		return None
	pattern = f"(^|[, \n])({'|'.join(prefixes)}):"
	if not frappe.db.sql("select 1 from `tabItem` where custom_kode_lama regexp %s limit 1", (pattern,)):
		return None
	return {"branch_warehouses": tuple(warehouses), "branch_code": pattern}


BRANCH_CONDITION = """(it.custom_kode_lama regexp %(branch_code)s or exists (
	select 1 from `tabBin` bb where bb.item_code = it.name and bb.warehouse in %(branch_warehouses)s
))"""


def _item_conditions(filters, alias):
	"""Build a parametrized WHERE fragment + params for the item filters.

	``alias`` is the table alias that exposes ``item_code``, ``item_name`` and
	``item_group`` (the Item table or an invoice item child table). The
	description filter matches ``item_name``, the text shown as Description.
	"""
	conds, params = [], {}
	groups = _item_groups_with_descendants(filters.get("item_group"))
	if groups:
		conds.append(f"{alias}.item_group in %(item_groups)s")
		params["item_groups"] = tuple(groups)
	items = _as_list(filters.get("item"))
	if items:
		conds.append(f"{alias}.item_code in %(items)s")
		params["items"] = tuple(items)
	# Item Code is Item.custom_id, Brand is Item.brand: both through the Item table so they
	# work for any alias, including invoice item child tables.
	custom_id = (filters.get("custom_id") or "").strip()
	if custom_id:
		conds.append(
			f"{alias}.item_code in (select ci.name from `tabItem` ci where ci.custom_id like %(custom_id)s)"
		)
		params["custom_id"] = "%" + custom_id.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
	brands = _as_list(filters.get("brand"))
	if brands:
		conds.append(f"{alias}.item_code in (select bi.name from `tabItem` bi where bi.brand in %(brands)s)")
		params["brands"] = tuple(brands)
	# Description: every word must appear in the item name, in any order ("milk choco").
	for i, word in enumerate((filters.get("description") or "").split()):
		key = f"desc_{i}"
		conds.append(f"{alias}.item_name like %({key})s")
		params[key] = "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
	return " and ".join(conds), params


def _matching_items(filters, company):
	"""Enabled items matching the filters that ``company`` may use, capped at ITEM_LIMIT.

	Only those of the user's branch, unless ``all_items`` is set.
	"""
	conds, params = _item_conditions(filters, "it")
	params.update({"limit": ITEM_LIMIT, "company": company})
	where = """it.disabled = 0
		and (it.restrict_to_companies = 0 or exists (
			select 1 from `tabCompany Restriction` cr
			where cr.parenttype = 'Item' and cr.parentfield = 'allowed_companies'
				and cr.parent = it.name and cr.company = %(company)s
		))"""
	if conds:
		where += " and " + conds
	branch = None if cint(filters.get("all_items")) else _branch_scope(company)
	if branch:
		where += " and " + BRANCH_CONDITION
		params.update(branch)
	return frappe.db.sql(
		f"""
		select it.item_code, it.custom_id, it.item_name, it.brand, it.stock_uom
		from `tabItem` it
		where {where}
		order by it.item_code
		limit %(limit)s
		""",
		params,
		as_dict=True,
	)


@frappe.whitelist()
def get_item_options(txt="", company=None, all_items=0):
	"""Choices of the Item filter: what the user may read, minus items of other companies and branches."""
	company = resolve_company(company, "Bin")
	options = search_link("Item", txt or "", page_length=0)
	if not options:
		return []
	blocked = set(get_blocked_masters("Item", [o["value"] for o in options], [company]))
	options = [o for o in options if o["value"] not in blocked]
	branch = None if cint(all_items) else _branch_scope(company)
	if branch:
		own = set(frappe.db.sql_list(f"select it.name from `tabItem` it where {BRANCH_CONDITION}", branch))
		options = [o for o in options if o["value"] in own]
	return options


# ---------------------------------------------------------------------------
# Purchase tab and HPP access
#
# The Purchase tab shows purchase prices and suppliers. Who may see it is set
# in BP Settings > Inquiry Purchase Roles. The HPP column (Balance and
# Price List tabs, item detail) follows BP Settings > Inquiry HPP Roles, the
# old program's "Inquiry Harga Pokok" right. System Manager always sees both.
# ---------------------------------------------------------------------------
def _has_inquiry_role(parentfield, user=None):
	roles = set(frappe.get_roles(user or frappe.session.user))
	if "System Manager" in roles:
		return True
	allowed = frappe.get_all(
		"BP Inquiry Purchase Role",
		filters={"parent": "BP Settings", "parentfield": parentfield},
		pluck="role",
	)
	return bool(roles.intersection(allowed))


def can_view_purchase(user=None):
	return _has_inquiry_role("inquiry_purchase_roles", user)


def can_view_hpp(user=None):
	return _has_inquiry_role("inquiry_hpp_roles", user)


@frappe.whitelist()
def get_context():
	"""What the page needs before it draws its tabs."""
	# Any company the user may pick: the default one can be open while another is limited.
	companies = allowed_docs("Company", "Bin") or frappe.get_all("Company", pluck="name")
	return {
		"show_purchase": can_view_purchase(),
		"show_hpp": can_view_hpp(),
		"branch_items": any(_branch_scope(company) for company in companies),
	}


# ---------------------------------------------------------------------------
# Balance tab
# ---------------------------------------------------------------------------
@frappe.whitelist()
def get_balance(filters=None):
	filters = _parse_filters(filters)

	company = resolve_company(filters.get("company"), "Bin")
	warehouses = _leaf_warehouses(company)

	# Resolve the matching items first (capped) so the Bin join never truncates an item's
	# warehouse rows mid-pivot when filters are broad / empty.
	items = _matching_items(filters, company)

	hpp = _item_hpp([it.item_code for it in items], company)
	by_item = {}
	for it in items:
		row = {
			"item_code": it.item_code,
			"custom_id": it.custom_id,
			"item_name": it.item_name,
			"brand": it.brand,
			"stock_uom": it.stock_uom,
			"total_qty": 0.0,
			"hpp": hpp.get(it.item_code, 0.0),
		}
		for wh in warehouses:
			row[wh] = 0.0
		by_item[it.item_code] = row

	if by_item and warehouses:
		bins = frappe.db.sql(
			"""
			select item_code, warehouse, actual_qty
			from `tabBin`
			where item_code in %(items)s and warehouse in %(whs)s
			""",
			{"items": tuple(by_item.keys()), "whs": tuple(warehouses)},
			as_dict=True,
		)
		for b in bins:
			item = by_item.get(b.item_code)
			if item is not None:
				item[b.warehouse] = flt(item.get(b.warehouse)) + flt(b.actual_qty)
				item["total_qty"] = flt(item["total_qty"]) + flt(b.actual_qty)

	columns = [
		{"label": _("ID"), "fieldname": "item_code", "fieldtype": "Link"},
		{"label": _("Item Code"), "fieldname": "custom_id", "fieldtype": "Data"},
		{"label": _("Description"), "fieldname": "item_name", "fieldtype": "Data"},
		{"label": _("Brand"), "fieldname": "brand", "fieldtype": "Link"},
	]
	for wh in warehouses:
		columns.append({"label": wh, "fieldname": wh, "fieldtype": "Float"})
	columns += [
		{"label": _("Unit"), "fieldname": "stock_uom", "fieldtype": "Data"},
		{"label": _("Total Qty"), "fieldname": "total_qty", "fieldtype": "Float"},
		{"label": _("HPP"), "fieldname": "hpp", "fieldtype": "Currency"},
	]

	return _strip_hpp({"company": company, "columns": columns, "data": list(by_item.values())})


def _item_hpp(item_codes, company):
	"""HPP per item code in the warehouses of ``company``, in one query.

	Cost comes from Bin, not from Item.valuation_rate.

	Stock transactions (Stock Reconciliation included) never update Item.valuation_rate, only
	Bin. Weighted average over the bins that hold stock; an item without stock uses the plain
	average of its Bin rates, then Item.valuation_rate as the last resort.
	"""
	item_codes = tuple(item_codes)
	if not item_codes:
		return {}

	rows = frappe.db.sql(
		"""
		select it.item_code, it.valuation_rate as item_rate,
			sum(case when b.actual_qty > 0 then b.stock_value else 0 end) as stock_value,
			sum(case when b.actual_qty > 0 then b.actual_qty else 0 end) as qty,
			avg(case when b.valuation_rate > 0 then b.valuation_rate end) as bin_rate
		from `tabItem` it
		left join `tabBin` b on b.item_code = it.item_code
			and b.warehouse in (select w.name from `tabWarehouse` w where w.company = %(company)s)
		where it.item_code in %(items)s
		group by it.item_code, it.valuation_rate
		""",
		{"items": item_codes, "company": company},
		as_dict=True,
	)
	hpp = {}
	for r in rows:
		if flt(r.qty) > 0 and flt(r.stock_value) > 0:
			hpp[r.item_code] = flt(r.stock_value) / flt(r.qty)
		else:
			hpp[r.item_code] = flt(r.bin_rate) or flt(r.item_rate)
	return hpp


def _strip_hpp(result):
	"""Drop the HPP column and values for users without Inquiry HPP Roles."""
	if can_view_hpp():
		return result
	result["columns"] = [c for c in result["columns"] if c["fieldname"] != "hpp"]
	for row in result["data"]:
		row.pop("hpp", None)
	return result


# ---------------------------------------------------------------------------
# Sales tab
# ---------------------------------------------------------------------------
@frappe.whitelist()
def get_sales(filters=None):
	filters = _parse_filters(filters)
	from_date = filters.get("from_date") or add_months(nowdate(), -3)
	to_date = filters.get("to_date") or nowdate()

	conds, params = _item_conditions(filters, "sii")
	params.update({"from_date": getdate(from_date), "to_date": getdate(to_date), "limit": HISTORY_LIMIT})
	params["company"] = resolve_company(filters.get("company"), "Sales Invoice")

	# Lines without an item (e.g. a credit note booked straight to an account) are not item history.
	where = (
		"si.docstatus = 1 and si.company = %(company)s"
		" and si.posting_date between %(from_date)s and %(to_date)s"
		" and ifnull(sii.item_code, '') != ''"
	)
	if conds:
		where += " and " + conds
	if filters.get("customer"):
		where += " and si.customer = %(customer)s"
		params["customer"] = filters["customer"]
	territories = allowed_docs("Territory", "Sales Invoice")
	if territories:
		where += (
			" and si.customer in (select c.name from `tabCustomer` c where c.territory in %(territories)s)"
		)
		params["territories"] = tuple(territories)

	data = frappe.db.sql(
		f"""
		select sii.item_code, itm.custom_id, sii.item_name, itm.brand, si.posting_date as date,
		       sii.qty, sii.uom as unit, si.currency as ccy, sii.rate as price,
		       si.customer as cust, si.name as do_no,
		       si.customer_name as party_name, si.remarks
		from `tabSales Invoice Item` sii
		join `tabSales Invoice` si on si.name = sii.parent
		left join `tabItem` itm on itm.name = sii.item_code
		where {where}
		order by si.posting_date desc, si.name
		limit %(limit)s
		""",
		params,
		as_dict=True,
	)

	columns = [
		{"label": _("ID"), "fieldname": "item_code", "fieldtype": "Link"},
		{"label": _("Item Code"), "fieldname": "custom_id", "fieldtype": "Data"},
		{"label": _("Description"), "fieldname": "item_name", "fieldtype": "Data"},
		{"label": _("Brand"), "fieldname": "brand", "fieldtype": "Link"},
		{"label": _("Date"), "fieldname": "date", "fieldtype": "Date"},
		{"label": _("Qty"), "fieldname": "qty", "fieldtype": "Float"},
		{"label": _("Unit"), "fieldname": "unit", "fieldtype": "Data"},
		{"label": _("Ccy"), "fieldname": "ccy", "fieldtype": "Data"},
		{"label": _("Price"), "fieldname": "price", "fieldtype": "Currency"},
		{"label": _("Cust."), "fieldname": "cust", "fieldtype": "Link"},
		{"label": _("DO No."), "fieldname": "do_no", "fieldtype": "Link"},
	]

	return {"company": params["company"], "columns": columns, "data": _clean_remarks(data)}


# ---------------------------------------------------------------------------
# Purchase tab
# ---------------------------------------------------------------------------
@frappe.whitelist()
def get_purchase(filters=None):
	if not can_view_purchase():
		frappe.throw(_("You are not allowed to see purchase prices."), frappe.PermissionError)

	filters = _parse_filters(filters)
	from_date = filters.get("from_date") or add_months(nowdate(), -3)
	to_date = filters.get("to_date") or nowdate()

	conds, params = _item_conditions(filters, "pii")
	params.update({"from_date": getdate(from_date), "to_date": getdate(to_date), "limit": HISTORY_LIMIT})
	params["company"] = resolve_company(filters.get("company"), "Purchase Invoice")

	# Lines without an item (e.g. a credit note booked straight to an account) are not item history.
	where = (
		"pi.docstatus = 1 and pi.company = %(company)s"
		" and pi.posting_date between %(from_date)s and %(to_date)s"
		" and ifnull(pii.item_code, '') != ''"
	)
	if conds:
		where += " and " + conds
	if filters.get("supplier"):
		where += " and pi.supplier = %(supplier)s"
		params["supplier"] = filters["supplier"]

	data = frappe.db.sql(
		f"""
		select pii.item_code, itm.custom_id, pii.item_name, itm.brand, pi.posting_date as date,
		       pii.qty, pii.uom as unit, pi.currency as ccy, pii.rate as price,
		       pi.is_return as rtn, pi.supplier as supp, pi.name as purchase_no,
		       pi.bill_no as supp_do_no,
		       pi.supplier_name as party_name, pi.remarks
		from `tabPurchase Invoice Item` pii
		join `tabPurchase Invoice` pi on pi.name = pii.parent
		left join `tabItem` itm on itm.name = pii.item_code
		where {where}
		order by pi.posting_date desc, pi.name
		limit %(limit)s
		""",
		params,
		as_dict=True,
	)

	columns = [
		{"label": _("ID"), "fieldname": "item_code", "fieldtype": "Link"},
		{"label": _("Item Code"), "fieldname": "custom_id", "fieldtype": "Data"},
		{"label": _("Description"), "fieldname": "item_name", "fieldtype": "Data"},
		{"label": _("Brand"), "fieldname": "brand", "fieldtype": "Link"},
		{"label": _("Date"), "fieldname": "date", "fieldtype": "Date"},
		{"label": _("Qty"), "fieldname": "qty", "fieldtype": "Float"},
		{"label": _("Unit"), "fieldname": "unit", "fieldtype": "Data"},
		{"label": _("Ccy"), "fieldname": "ccy", "fieldtype": "Data"},
		{"label": _("Price"), "fieldname": "price", "fieldtype": "Currency"},
		{"label": _("Rtn"), "fieldname": "rtn", "fieldtype": "Check"},
		{"label": _("Supp."), "fieldname": "supp", "fieldtype": "Link"},
		{"label": _("Purchase No."), "fieldname": "purchase_no", "fieldtype": "Link"},
		{"label": _("Supp DO No."), "fieldname": "supp_do_no", "fieldtype": "Data"},
	]

	return {"company": params["company"], "columns": columns, "data": _clean_remarks(data)}


# ---------------------------------------------------------------------------
# Price List tab
# ---------------------------------------------------------------------------
@frappe.whitelist()
def get_price_list(filters=None):
	filters = _parse_filters(filters)

	company = resolve_company(filters.get("company"), "Bin")
	warehouses = _leaf_warehouses(company)

	item_meta = {it.item_code: it for it in _matching_items(filters, company)}
	item_codes = list(item_meta)
	if not item_codes:
		return _strip_hpp({"company": company, "columns": _price_list_columns([]), "data": []})

	selling_lists = frappe.get_all(
		"Price List",
		filters={"selling": 1, "enabled": 1},
		order_by="name",
		pluck="name",
	)

	hpp = _item_hpp(item_codes, company)

	# Total stock per item (company leaf warehouses the user may see).
	stock = {}
	if warehouses:
		bins = frappe.db.sql(
			"""
			select item_code, sum(actual_qty) as qty
			from `tabBin`
			where item_code in %(items)s and warehouse in %(whs)s
			group by item_code
			""",
			{"items": tuple(item_codes), "whs": tuple(warehouses)},
			as_dict=True,
		)
		stock = {b.item_code: flt(b.qty) for b in bins}

	# Selling item prices.
	prices = frappe.db.sql(
		"""
		select item_code, uom, price_list, price_list_rate, currency
		from `tabItem Price`
		where selling = 1 and item_code in %(items)s
		""",
		{"items": tuple(item_codes)},
		as_dict=True,
	)

	# Pivot keyed by (item_code, uom).
	by_key = {}
	for p in prices:
		uom = p.uom or item_meta.get(p.item_code, {}).get("stock_uom")
		key = (p.item_code, uom)
		row = by_key.get(key)
		if row is None:
			meta = item_meta.get(p.item_code, {})
			row = {
				"item_code": p.item_code,
				"custom_id": meta.get("custom_id"),
				"item_name": meta.get("item_name"),
				"brand": meta.get("brand"),
				"ccy": p.currency,
				"qty": stock.get(p.item_code, 0.0),
				"unit": uom,
				"hpp": hpp.get(p.item_code, 0.0),
			}
			for pl in selling_lists:
				row[pl] = None
			by_key[key] = row
		if not row.get("ccy"):
			row["ccy"] = p.currency
		row[p.price_list] = flt(p.price_list_rate)

	return _strip_hpp(
		{"company": company, "columns": _price_list_columns(selling_lists), "data": list(by_key.values())}
	)


def _price_list_columns(selling_lists):
	columns = [
		{"label": _("ID"), "fieldname": "item_code", "fieldtype": "Link"},
		{"label": _("Item Code"), "fieldname": "custom_id", "fieldtype": "Data"},
		{"label": _("Description"), "fieldname": "item_name", "fieldtype": "Data"},
		{"label": _("Brand"), "fieldname": "brand", "fieldtype": "Link"},
		{"label": _("Ccy"), "fieldname": "ccy", "fieldtype": "Data"},
		{"label": _("Qty"), "fieldname": "qty", "fieldtype": "Float"},
		{"label": _("Unit"), "fieldname": "unit", "fieldtype": "Data"},
	]
	for pl in selling_lists:
		columns.append({"label": pl, "fieldname": pl, "fieldtype": "Currency"})
	columns.append({"label": _("HPP"), "fieldname": "hpp", "fieldtype": "Currency"})
	return columns


# ---------------------------------------------------------------------------
# Item detail subform (per-UOM pack + selling prices + image)
# ---------------------------------------------------------------------------
@frappe.whitelist()
def get_item_detail(item_code, company=None):
	"""Detail panel for a single item: image, meta, and a per-UOM pack/price table."""
	if not item_code:
		return {}
	company = resolve_company(company, "Bin")
	if get_blocked_masters("Item", [item_code], [company]):
		return {}

	item = frappe.db.get_value(
		"Item",
		item_code,
		["item_code", "item_name", "stock_uom", "image"],
		as_dict=True,
	)
	if not item:
		return {}

	selling_lists = frappe.get_all(
		"Price List",
		filters={"selling": 1, "enabled": 1},
		order_by="name",
		pluck="name",
	)

	# UOM rows: stock UOM (pack = 1) plus the item's UOM conversion rows.
	uom_rows = {}

	def _row(uom):
		row = uom_rows.get(uom)
		if row is None:
			row = {"uom": uom, "pack": None, "ccy": None}
			for pl in selling_lists:
				row[pl] = None
			uom_rows[uom] = row
		return row

	if item.stock_uom:
		_row(item.stock_uom)["pack"] = 1.0

	conversions = frappe.get_all(
		"UOM Conversion Detail",
		filters={"parent": item_code},
		fields=["uom", "conversion_factor"],
	)
	for conv in conversions:
		_row(conv.uom)["pack"] = flt(conv.conversion_factor)

	# Selling prices per UOM.
	prices = frappe.db.sql(
		"""
		select uom, price_list, price_list_rate, currency
		from `tabItem Price`
		where selling = 1 and item_code = %s
		""",
		(item_code,),
		as_dict=True,
	)
	for p in prices:
		uom = p.uom or item.stock_uom
		row = _row(uom)
		row[p.price_list] = flt(p.price_list_rate)
		if not row.get("ccy"):
			row["ccy"] = p.currency

	detail = {
		"item_code": item.item_code,
		"item_name": item.item_name,
		"stock_uom": item.stock_uom,
		"image": item.image,
		"price_lists": selling_lists,
		"uoms": list(uom_rows.values()),
	}
	if can_view_hpp():
		detail["hpp"] = _item_hpp([item_code], company).get(item_code, 0.0)
	return detail
