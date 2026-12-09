"""Shared behaviour of the two ND6 transaction batches (HT-238): Import ND6 Sales and Import ND6 Purchase.

A batch is a staging table. "Baca File" (a save) parses the attached ND6 export and lists one row per ND6 document with
its check result, documents that need work first; the user completes what the file cannot give (Customer, Sales
Person, No Invoice Nestle) in the row itself, and every save checks again. Values the user put in a row are kept when
the file is read again (matched on the ND6 number). Submit creates the ERP documents for the rows marked Baru, all or
nothing; a row Ditahan blocks it. The goods are read from the file again at Submit.

Accounts are not chosen per batch (Bry, 2026-11-30): every account comes from the masters' defaults, except the
Nestle income account, which BP Settings may set.

Subclasses set ROW_DOCTYPE, KIND, KIND_LABEL, REQUIRED_SETTINGS, KEPT_FIELDS and implement check_rows(rows, kept) and
create(cfg, rows, new_rows).
"""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cstr, flt, strip_html

from bp.utils.nd6_site import read_file, require, settings

INLINE_LIMIT = 30  # more new documents than this are created in a background job
JOB_STATUS_LENGTH = 140  # job_status is a Data field: varchar(140)
STATUS_ORDER = {"Ditahan": 0, "Baru": 1, "Berubah di ND6": 2, "Sudah ada": 3, "Dilewati": 4}


class ND6Batch(Document):
	ROW_DOCTYPE = None
	KIND = None
	KIND_LABEL = None
	REQUIRED_SETTINGS = ()
	KEPT_FIELDS = ()  # row fields the user may fill, kept across re-reads

	def validate(self):
		if self._action in ("save", "submit") and self.file:
			self.analyse()

	def before_submit(self):
		held = [r for r in self.rows if r.status == "Ditahan"]
		if held:
			lines = [f"{r.nd_no}: {r.message}" for r in held[:30]]
			more = len(held) - len(lines)
			frappe.throw(
				_("{0} baris Ditahan, lengkapi atau perbaiki dulu:<br>{1}{2}").format(
					len(held), "<br>".join(lines), f"<br>... dan {more} lagi" if more > 0 else ""
				)
			)
		if not any(r.status == "Baru" for r in self.rows):
			frappe.throw(_("Tidak ada dokumen baru di file ini."))

	def on_submit(self):
		new = sum(1 for r in self.rows if r.status == "Baru")
		if new > INLINE_LIMIT:
			self.db_set("job_status", "Antre")
			frappe.enqueue(
				create_documents_job, queue="long", timeout=3600, doctype=self.doctype, name=self.name,
				enqueue_after_commit=True,
			)
			frappe.msgprint(_("{0} dokumen dibuat di latar belakang. Lihat Status Proses.").format(new))
		else:
			created = self.create_documents()
			self.db_set("job_status", f"Selesai: {created} dokumen")

	# ------------------------------------------------------------------ reading and checking

	def read(self):
		return read_file(self.file, self.KIND, self.KIND_LABEL)

	def analyse(self):
		self.cfg = settings()
		require(self.cfg, *self.REQUIRED_SETTINGS)
		rows = self.read()
		self.total_lines = len(rows)
		kept = {r.nd_no: {f: r.get(f) for f in self.KEPT_FIELDS if r.get(f)} for r in self.rows}
		self.set("rows", [])
		self.warnings = ""
		self.check_rows(rows, kept)
		# what needs work first: Ditahan, then Baru and Berubah di ND6; file order within a status
		self.rows.sort(key=lambda r: STATUS_ORDER.get(r.status, 9))
		for i, r in enumerate(self.rows, 1):
			r.idx = i
		self.total_documents = len(self.rows)
		self.total_nd = sum(flt(r.nd_total) for r in self.rows if r.status != "Dilewati")
		self.total_erp = sum(flt(r.erp_total) for r in self.rows if r.status != "Dilewati")

	def allowance(self, built):
		"""Difference between Hicom and ND6 totals explained by rounding: the setting plus each line's worst case."""
		return self.cfg.tolerance + sum(b["max_rounding"] for b in built)

	def warn(self, text):
		self.warnings = (self.warnings + "\n" if self.warnings else "") + text

	# ------------------------------------------------------------------ creating

	def create_documents(self):
		"""Create the ERP documents for every row still marked Baru. All or nothing: an error rolls back the whole
		transaction (the caller's), so no half-imported batch is left."""
		self.cfg = settings()
		new_rows = [r for r in self.rows if r.status == "Baru"]
		frappe.flags.bp_nd_import = True
		try:
			return self.create(self.cfg, self.read(), new_rows)
		finally:
			frappe.flags.bp_nd_import = False

	def mark(self, row, document):
		frappe.db.set_value(self.ROW_DOCTYPE, row.name, {"erp_document": document, "status": "Sudah ada"},
			update_modified=False)


def create_documents_job(doctype, name):
	doc = frappe.get_doc(doctype, name)
	doc.db_set("job_status", "Berjalan")
	frappe.db.commit()
	try:
		created = doc.create_documents()
		doc.db_set("job_status", f"Selesai: {created} dokumen")
		frappe.db.commit()
	except Exception as e:
		frappe.db.rollback()
		frappe.log_error(title=f"{doctype} {name} gagal")
		doc.db_set("job_status", failure_status(e))
		frappe.db.commit()


def failure_status(error):
	"""Status Proses of a failed job: plain text that fits the field. ERPNext errors carry HTML (bold, item links).
	Before 2026-12-09 the message was cut before the prefix and with its HTML, so it did not fit, the save failed and
	the batch stayed "Berjalan" (IND6SI-2026-00008, 2026-12-08)."""
	text = " ".join(strip_html(cstr(error)).split())
	return f"Gagal, tidak ada dokumen dibuat: {text}"[:JOB_STATUS_LENGTH]
