# Copyright (c) 2026, Hicom System and contributors
# For license information, please see license.txt

"""Import ND6 Purchase: Nestle purchases from ND6 Export Pembelian, per item and with stock (HT-238). One submitted
Purchase Invoice with Update Stock per ND6 GRN, supplier from BP Settings.

The rows are a staging table, one per GRN. No Invoice Nestle comes from the file's deliveryNumber; where it is empty
the user types it in the row and saves to check again. Spec: Client/BP/bp-dev/spec/2026-11-29-import-nd6-prototype.md.
"""

import frappe
from frappe.utils import flt, getdate

from bp.utils import nd6
from bp.utils.nd6_batch import ND6Batch
from bp.utils.nd6_site import company, item_map

PURCHASE_TIME = "06:00:00"  # ND6 gives no times: goods in before goods out (18:00) on the same day


class ImportND6Purchase(ND6Batch):
	ROW_DOCTYPE = "Import ND6 Purchase Row"
	KIND = "purchase"
	KIND_LABEL = "Import ND6 Purchase (perlu Export Pembelian)"
	REQUIRED_SETTINGS = ("warehouse", "cutover", "supplier")
	KEPT_FIELDS = ("bill_no",)

	def check_rows(self, rows, kept):
		groups = nd6.group_by(rows, "documentNumber")
		dates = sorted(r["documentDate"] for r in rows)
		self.from_date, self.to_date = (dates[0], dates[-1]) if dates else (None, None)
		self.supplier = self.cfg.supplier
		items = item_map({r["productCode"] for r in rows})
		existing = {
			d.custom_nd_doc_no: d
			for d in frappe.get_all(
				"Purchase Invoice",
				filters={"custom_nd_doc_no": ["in", list(groups)], "docstatus": ["<", 2]},
				fields=["name", "custom_nd_doc_no", "net_total", "bill_no"],
			)
		}
		for grn, lines in groups.items():
			head = lines[0]
			doc_date = getdate(head["documentDate"])
			ex = existing.get(grn)
			bill_no = (ex.bill_no if ex else None) or kept.get(grn, {}).get("bill_no") or head.get("deliveryNumber") or ""
			built, problems = self.purchase_lines(lines, items)
			row = dict(
				nd_no=grn, nd_date=doc_date, vendor_code=head.get("vendorID"), bill_no=bill_no, lines=len(lines),
				nd_qty=sum(flt(x["qtyPurchase"]) for x in lines),
				nd_total=sum(b["nd_amount"] for b in built), erp_total=sum(b["amount"] for b in built),
			)
			if doc_date < self.cfg.cutover:
				row.update(status="Dilewati", message="Sebelum cut-over")
			elif ex:
				same = abs(flt(ex.net_total) - row["nd_total"]) <= self.allowance(built)
				row.update(status="Sudah ada" if same else "Berubah di ND6", erp_document=ex.name)
				if not same:
					row["message"] = f"Total Hicom {flt(ex.net_total):,.2f}"
			elif problems:
				row.update(status="Ditahan", message="; ".join(problems))
			elif not bill_no:
				row.update(status="Ditahan", message="Isi No Invoice Nestle (kosong di file)")
			elif other := frappe.db.get_value(
				"Purchase Invoice", {"supplier": self.cfg.supplier, "bill_no": bill_no, "docstatus": ["<", 2]}
			):
				row.update(status="Ditahan", message=f"No Invoice Nestle sudah dipakai {other}")
			elif abs(row["erp_total"] - row["nd_total"]) > self.allowance(built):
				row.update(status="Ditahan", message=f"Selisih {row['erp_total'] - row['nd_total']:,.2f} lebih dari pembulatan")
			else:
				row.update(status="Baru")
			self.append("rows", row)
		self.check_duplicate_bill_no()

	def check_duplicate_bill_no(self):
		"""Two new GRNs carrying the same No Invoice Nestle would both pass the ERP check above."""
		seen = {}
		for r in self.rows:
			if r.status != "Baru":
				continue
			if r.bill_no in seen:
				r.status, r.message = "Ditahan", f"No Invoice Nestle sama dengan {seen[r.bill_no]} di batch ini"
			else:
				seen[r.bill_no] = r.nd_no

	def purchase_lines(self, lines, items):
		built, problems = [], []
		for line in lines:
			item = items.get(line["productCode"])
			reasons = nd6.unsupported_purchase(line)
			if reasons:
				problems.append(f"{line['productCode']}: " + ", ".join(reasons))
				continue
			if not item:
				problems.append(f"Produk {line['productCode']} belum ada di Hicom: import dengan Import ND6 Product")
				continue
			b = nd6.purchase_line(line, item.case_factor)
			if b:
				b["item_code"] = item.item_code
				built.append(b)
		return built, problems

	def create(self, cfg, rows, new_rows):
		groups = nd6.group_by(rows, "documentNumber")
		items = item_map({r["productCode"] for r in rows})
		comp = company()
		has_nd_doc_no = frappe.db.has_column("Purchase Invoice", "custom_nd_doc_no")
		for row in sorted(new_rows, key=lambda r: (str(r.nd_date), r.nd_no)):
			head = groups[row.nd_no][0]
			built, problems = self.purchase_lines(groups[row.nd_no], items)
			if problems:
				frappe.throw(f"{row.nd_no}: " + "; ".join(problems))
			pi = frappe.get_doc(
				{
					"doctype": "Purchase Invoice",
					"company": comp,
					"supplier": cfg.supplier,
					"posting_date": str(getdate(row.nd_date)),
					"set_posting_time": 1,
					"posting_time": PURCHASE_TIME,
					"bill_no": row.bill_no,
					"bill_date": head.get("deliveryDate") or str(getdate(row.nd_date)),
					"update_stock": 1,
					"set_warehouse": cfg.warehouse,
					"ignore_pricing_rule": 1,
					"remarks": f"ND6 {row.nd_no} ({self.doctype} {self.name})",
					"items": [
						{
							"item_code": b["item_code"],
							"uom": b["uom"],
							"conversion_factor": b["conversion_factor"],
							"qty": b["qty"],
							"rate": b["rate"],
							"warehouse": cfg.warehouse,
						}
						for b in built
					],
				}
			)
			if has_nd_doc_no:
				pi.custom_nd_doc_no = row.nd_no
			# the batch's own permission is the gate, like Import ND Invoice
			pi.insert(ignore_permissions=True)
			pi.flags.ignore_permissions = True
			pi.submit()
			self.mark(row, pi.name)
		return len(new_rows)
