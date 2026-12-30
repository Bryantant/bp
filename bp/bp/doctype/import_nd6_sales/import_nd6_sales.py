# Copyright (c) 2026, Hicom System and contributors
# For license information, please see license.txt

"""Import ND6 Sales: Nestle sales from ND6 Export Faktur Penjualan (Only Delivered Invoices), per item and with stock
(HT-238). One submitted Sales Invoice with Update Stock per ND6 invoice, named after the ND6 number like Import ND
Invoice does.

The rows are a staging table, one per ND6 invoice. Customer comes from Customer in ND, Sales Person from ND Salesman
Code; where the master gives none, the user picks it in the row (picking one fills the other rows of the same ND6
code) and saves to check again. Accounts follow the masters' defaults; the income account comes from BP Settings
(Income Account Nestle) when set. Spec: Client/BP/bp-dev/spec/2026-11-29-import-nd6-prototype.md.
"""

import frappe
from frappe.utils import add_days, cint, flt, getdate

from bp.utils import nd6
from bp.utils.nd6_batch import ND6Batch
from bp.utils.nd6_site import company, item_map, salesman_map

# ND6 gives no times, and manual returns carry their real entry time (often after 18:00), so sales go last in the day.
# Not 23:59:59: Import ND6 Sales Return puts a same-day return 1 second after its invoice, still inside the day.
SALES_TIME = "23:59:00"


class ImportND6Sales(ND6Batch):
	ROW_DOCTYPE = "Import ND6 Sales Row"
	KIND = "salesinvoice"
	KIND_LABEL = "Import ND6 Sales (perlu Export Faktur Penjualan)"
	REQUIRED_SETTINGS = ("warehouse", "cutover", "price_list")
	KEPT_FIELDS = ("customer", "sales_person")

	def check_rows(self, rows, kept):
		groups = nd6.group_by(rows, "invoiceNumber")
		dates = sorted(r["invoiceDate"] for r in rows)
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
				filters={"custom_nd_invoice_no": ["in", list(groups)], "docstatus": ["<", 2]},
				fields=["name", "custom_nd_invoice_no", "net_total", "update_stock", "customer", "bp_sales_person"],
			)
		}
		unmapped = set()
		# fetch_from does not run for rows filled on the server, so the names are read here
		names = dict(frappe.get_all("Customer", fields=["name", "customer_name"], as_list=True))
		for number, lines in groups.items():
			head = lines[0]
			inv_date = getdate(head["invoiceDate"])
			code, salesman_code = head["soldtoCustomerID"], head.get("salesmanID") or ""
			mine = kept.get(number, {})
			ex = existing.get(number)
			if ex:  # an invoice already in ERP shows what ERP holds, not a value typed in the row
				customer, sales_person = ex.customer, ex.bp_sales_person
			else:
				customer = mine.get("customer") or customers.get(code)
				sales_person = mine.get("sales_person") or salesmen.get(salesman_code)
			built, problems = self.sales_lines(lines, items)
			row = dict(
				nd_no=number, nd_date=inv_date, customer_code=code, customer=customer, salesman_code=salesman_code,
				sales_person=sales_person, lines=len(lines), nd_qty=sum(flt(x["qtySold"]) for x in lines),
				nd_total=sum(b["nd_amount"] for b in built), erp_total=sum(b["amount"] for b in built),
			)
			if inv_date < self.cfg.cutover:
				row.update(status="Dilewati", message="Sebelum cut-over (pakai Import ND Invoice)")
			elif ex:
				same = abs(flt(ex.net_total) - row["nd_total"]) <= self.allowance(built)
				row.update(erp_document=ex.name, status="Sudah ada" if same else "Berubah di ND6")
				if not cint(ex.update_stock):
					row["message"] = "Sudah ada sebagai invoice placeholder (tanpa barang)"
				elif not same:
					row["message"] = f"Total Hicom {flt(ex.net_total):,.2f}"
			elif frappe.db.exists("Sales Invoice", number):
				row.update(status="Ditahan", message=f"Sales Invoice {number} sudah ada (dipakai sebagai nama)")
			elif not built and not problems:
				row.update(status="Dilewati", message="Tidak ada barang (semua qty 0)")
			else:
				issues = []
				if not customer:
					issues.append(f"pilih Customer (tidak ada Customer dengan Customer in ND = {code})")
				if not sales_person:
					issues.append(f"pilih Sales Person (salesman ND6 {salesman_code or 'kosong'} belum dipetakan)")
					unmapped.add(salesman_code)
				if problems:
					issues.extend(problems)
				elif abs(row["erp_total"] - row["nd_total"]) > self.allowance(built):
					issues.append(f"selisih {row['erp_total'] - row['nd_total']:,.2f} lebih dari pembulatan")
				row.update(status="Ditahan", message="; ".join(issues)) if issues else row.update(status="Baru")
			row["customer_name"] = names.get(customer) if customer else None
			self.append("rows", row)
		if unmapped:
			self.warn("Salesman ND6 tanpa Sales Person: " + ", ".join(sorted(unmapped)) + ". Pilih di baris, atau "
				"isi ND Salesman Code di master Sales Person supaya terpetakan otomatis di batch berikutnya.")
		if self.from_date:
			gone = frappe.get_all(
				"Sales Invoice",
				filters={
					"docstatus": 1,
					"update_stock": 1,
					"is_return": 0,
					"custom_nd_invoice_no": ["is", "set"],
					"posting_date": ["between", [self.from_date, self.to_date]],
				},
				pluck="custom_nd_invoice_no",
			)
			gone = sorted(set(gone) - set(groups))
			if gone:
				self.warn("Invoice di Hicom yang tidak ada di file (mungkin dibatalkan di ND6, periksa): " + ", ".join(gone))

	def sales_lines(self, lines, items):
		built, problems = [], []
		for line in lines:
			if not flt(line["qtySold"]):
				continue
			reasons = nd6.unsupported_sales(line)
			if reasons:
				problems.append(f"{line['productCode']}: " + ", ".join(reasons))
				continue
			item = items.get(line["productCode"])
			if not item:
				problems.append(f"Produk {line['productCode']} belum ada di Hicom: import dengan Import ND6 Product")
				continue
			b = nd6.sales_line(line, item.case_factor)
			b["item_code"] = item.item_code
			built.append(b)
		return built, problems

	def create(self, cfg, rows, new_rows):
		groups = nd6.group_by(rows, "invoiceNumber")
		items = item_map({r["productCode"] for r in rows})
		comp = company()
		income = {"income_account": cfg.income_account} if cfg.income_account else {}
		for row in sorted(new_rows, key=lambda r: (str(r.nd_date), r.nd_no)):
			head = groups[row.nd_no][0]
			built, problems = self.sales_lines(groups[row.nd_no], items)
			if problems or not built:
				frappe.throw(f"{row.nd_no}: " + ("; ".join(problems) or "tidak ada barang"))
			si = frappe.get_doc(
				{
					"doctype": "Sales Invoice",
					"company": comp,
					"customer": row.customer,
					"posting_date": str(getdate(row.nd_date)),
					"set_posting_time": 1,
					"posting_time": SALES_TIME,
					"due_date": str(add_days(getdate(row.nd_date), cint(head.get("term")))),
					"ignore_default_payment_terms_template": 1,
					"po_no": (head.get("customerPO") or "")[:140] or None,
					"update_stock": 1,
					"set_warehouse": cfg.warehouse,
					"selling_price_list": cfg.price_list,
					"ignore_pricing_rule": 1,
					"custom_nd_invoice_no": row.nd_no,
					"bp_sales_person": row.sales_person,
					"items": [
						{
							"item_code": b["item_code"],
							"uom": b["uom"],
							"conversion_factor": b["conversion_factor"],
							"qty": b["qty"],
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
			# the batch's own permission is the gate, like Import ND Invoice: its users need no Sales Invoice rights
			si.insert(ignore_permissions=True, set_name=row.nd_no)
			si.flags.ignore_permissions = True
			si.submit()
			self.mark(row, si.name)
		return len(new_rows)
