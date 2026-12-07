# Copyright (c) 2026, Hicom System and contributors
# For license information, please see license.txt

"""Import ND6 Sales Return: Nestle sales returns from ND6 Export Retur Penjualan, per item and with stock (HT-238).

One submitted credit note (Sales Invoice, Is Return, Update Stock into the Nestle warehouse) per ND6 return,
named after the ND6 return number. Without the returns ND6's stock cannot be followed in Hicom: in November 2026
32 invoices would take stock below zero, and with them none do.

A return of an ND6 invoice dated on or after the cut-over is made against that invoice (Return Against), which must
already be in Hicom per item (Import ND6 Sales). A return of an older invoice (still a placeholder from Import ND
Invoice) becomes a credit note without Return Against; the accountant matches it to the old invoice. Customer and
Sales Person come from the invoice returned when it is in Hicom, else from the masters; the user may pick them in the
row. Spec: Client/BP/bp-dev/spec/2026-11-29-import-nd6-prototype.md.
"""

import frappe
from frappe.utils import add_to_date, cint, flt, get_datetime, get_time, getdate

from bp.utils import nd6
from bp.utils.nd6_batch import ND6Batch
from bp.utils.nd6_site import company, item_map, salesman_map

RETURN_TIME = "12:00:00"  # ND6 gives no times: after goods in (06:00), before goods out (18:00) on the same day


class ImportND6SalesReturn(ND6Batch):
	ROW_DOCTYPE = "Import ND6 Sales Return Row"
	KIND = "salesreturn"
	KIND_LABEL = "Import ND6 Sales Return (perlu Export Retur Penjualan)"
	REQUIRED_SETTINGS = ("warehouse", "cutover", "price_list")
	KEPT_FIELDS = ("customer", "sales_person")

	def check_rows(self, rows, kept):
		groups = nd6.group_by(rows, "salesreturnNumber")
		dates = sorted(r["salesreturnDate"] for r in rows)
		self.from_date, self.to_date = (dates[0], dates[-1]) if dates else (None, None)
		items = item_map({r["productCode"] for r in rows})
		customers = {
			c.custom_nd_code: c.name
			for c in frappe.get_all(
				"Customer",
				filters={"custom_nd_code": ["in", list({r["soldtoCustomerID"] for r in rows})], "disabled": 0},
				fields=["name", "custom_nd_code"],
			)
		}
		salesmen = salesman_map({r.get("salesmanID") for r in rows})
		existing = {
			d.custom_nd_invoice_no: d
			for d in frappe.get_all(
				"Sales Invoice",
				filters={"custom_nd_invoice_no": ["in", list(groups)], "docstatus": ["<", 2], "is_return": 1},
				fields=["name", "custom_nd_invoice_no", "net_total", "customer", "bp_sales_person"],
			)
		}
		invoices = {
			d.name: d
			for d in frappe.get_all(
				"Sales Invoice",
				filters={"name": ["in", list({ls[0]["invoiceNumber"] for ls in groups.values()})], "docstatus": 1},
				fields=["name", "customer", "bp_sales_person", "update_stock", "is_return"],
			)
		}
		names = dict(frappe.get_all("Customer", fields=["name", "customer_name"], as_list=True))
		for number, lines in groups.items():
			head = lines[0]
			ret_date = getdate(head["salesreturnDate"])
			inv_no, inv_date = head["invoiceNumber"], getdate(head["invoiceDate"]) if head.get("invoiceDate") else None
			code, salesman_code = head["soldtoCustomerID"], head.get("salesmanID") or ""
			mine, ex, inv = kept.get(number, {}), existing.get(number), invoices.get(inv_no)
			after_cutover = bool(inv_date and inv_date >= self.cfg.cutover)
			if ex:
				customer, sales_person = ex.customer, ex.bp_sales_person
			elif after_cutover and inv:
				# a return against an invoice must carry that invoice's customer (ERPNext checks it); BP sometimes books
				# the sale under another customer than ND6's outlet (Dipin, 2026-12-01)
				customer = inv.customer
				sales_person = mine.get("sales_person") or inv.bp_sales_person or salesmen.get(salesman_code)
			else:
				customer = mine.get("customer") or (inv.customer if inv else None) or customers.get(code)
				sales_person = mine.get("sales_person") or (inv.bp_sales_person if inv else None) or salesmen.get(salesman_code)
			built, problems = self.return_lines(lines, items)
			row = dict(
				nd_no=number, nd_date=ret_date, invoice_no=inv_no, invoice_date=inv_date, customer_code=code,
				customer=customer, salesman_code=salesman_code, sales_person=sales_person, lines=len(lines),
				nd_qty=sum(flt(x["qtyReturn"]) for x in lines),
				nd_total=-sum(b["nd_amount"] for b in built), erp_total=-sum(b["amount"] for b in built),
			)
			if after_cutover and inv and cint(inv.update_stock):
				row["return_against"] = inv.name
			if ret_date < self.cfg.cutover:
				row.update(status="Dilewati", message="Sebelum cut-over")
			elif ex:
				same = abs(flt(ex.net_total) - row["nd_total"]) <= self.allowance(built)
				row.update(erp_document=ex.name, status="Sudah ada" if same else "Berubah di ND6")
				if not same:
					row["message"] = f"Total Hicom {flt(ex.net_total):,.2f}"
			elif frappe.db.exists("Sales Invoice", number):
				row.update(status="Ditahan", message=f"Sales Invoice {number} sudah ada (dipakai sebagai nama)")
			elif not built and not problems:
				row.update(status="Dilewati", message="Tidak ada barang (semua qty 0)")
			else:
				issues = []
				if after_cutover and not row.get("return_against"):
					issues.append(f"invoice {inv_no} belum ada di Hicom per barang: import dulu dengan Import ND6 Sales")
				if not customer:
					issues.append(f"pilih Customer (tidak ada Customer dengan Customer in ND = {code})")
				if not sales_person:
					issues.append(f"pilih Sales Person (salesman ND6 {salesman_code or 'kosong'} belum dipetakan)")
				if problems:
					issues.extend(problems)
				elif abs(row["erp_total"] - row["nd_total"]) > self.allowance(built):
					issues.append(f"selisih {row['erp_total'] - row['nd_total']:,.2f} lebih dari pembulatan")
				if issues:
					row.update(status="Ditahan", message="; ".join(issues))
				else:
					row.update(status="Baru", message=None if row.get("return_against") else
						f"Invoice {inv_no} sebelum cut-over: nota retur tanpa Return Against")
			row["customer_name"] = names.get(customer) if customer else None
			self.append("rows", row)

	def return_lines(self, lines, items):
		built, problems = [], []
		for line in lines:
			if not flt(line["qtyReturn"]):
				continue
			reasons = nd6.unsupported_sales(line)
			if reasons:
				problems.append(f"{line['productCode']}: " + ", ".join(reasons))
				continue
			item = items.get(line["productCode"])
			if not item:
				problems.append(f"Produk {line['productCode']} belum ada di Hicom: import dengan Import ND6 Product")
				continue
			b = nd6.return_line(line, item.case_factor)
			b["item_code"] = item.item_code
			built.append(b)
		return built, problems

	def create(self, cfg, rows, new_rows):
		groups = nd6.group_by(rows, "salesreturnNumber")
		items = item_map({r["productCode"] for r in rows})
		comp = company()
		income = {"income_account": cfg.income_account} if cfg.income_account else {}
		for row in sorted(new_rows, key=lambda r: (str(r.nd_date), r.nd_no)):
			built, problems = self.return_lines(groups[row.nd_no], items)
			posting_time = RETURN_TIME
			if row.return_against:
				# ERPNext wants a return after the invoice it returns: same day -> one second after it
				inv_date, inv_time = frappe.db.get_value("Sales Invoice", row.return_against, ["posting_date", "posting_time"])
				if getdate(inv_date) == getdate(row.nd_date) and get_time(inv_time) >= get_time(RETURN_TIME):
					posting_time = add_to_date(get_datetime(f"{inv_date} {get_time(inv_time)}"), seconds=1).strftime("%H:%M:%S")
			if problems or not built:
				frappe.throw(f"{row.nd_no}: " + ("; ".join(problems) or "tidak ada barang"))
			note = frappe.get_doc(
				{
					"doctype": "Sales Invoice",
					"company": comp,
					"customer": row.customer,
					"is_return": 1,
					"return_against": row.return_against or None,
					"posting_date": str(getdate(row.nd_date)),
					"set_posting_time": 1,
					"posting_time": posting_time,
					"due_date": str(getdate(row.nd_date)),
					"ignore_default_payment_terms_template": 1,
					"update_stock": 1,
					"set_warehouse": cfg.warehouse,
					"selling_price_list": cfg.price_list,
					"ignore_pricing_rule": 1,
					"custom_nd_invoice_no": row.nd_no,
					"bp_sales_person": row.sales_person,
					"remarks": f"Retur ND6 {row.nd_no} atas invoice {row.invoice_no} ({self.doctype} {self.name})",
					"items": [
						{
							"item_code": b["item_code"],
							"uom": b["uom"],
							"conversion_factor": b["conversion_factor"],
							"qty": -b["qty"],
							"price_list_rate": b["price_list_rate"],
							"custom_discount1_percentage": b["discount1_percentage"],
							"custom_discount2_percentage": b["discount2_percentage"],
							"custom_discount2_amount": b["discount2_amount"],
							"rate": b["rate"],
							"warehouse": cfg.warehouse,
							**income,
						}
						for b in built
					],
				}
			)
			# the batch's own permission is the gate, like Import ND Invoice
			note.insert(ignore_permissions=True, set_name=row.nd_no)
			note.flags.ignore_permissions = True
			note.submit()
			self.mark(row, note.name)
		return len(new_rows)
