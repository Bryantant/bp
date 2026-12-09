# Unit tests for bp.utils.nd6_batch: the Status Proses of a failed background job.

from unittest.mock import MagicMock, patch

from frappe.tests.utils import FrappeTestCase

from bp.utils import nd6_batch

# The error of IND6SI-2026-00008 on prod (2026-12-08): ERPNext's negative stock message, with HTML.
STOCK_ERROR = (
	'<strong>47.0</strong> unit <a href="/desk/item/B06116" style="font-weight: bold;">Item B06116: KOKO KRUNCH '
	'Combo Pack 48\'s x 25g x 6</a> diperlukan di <strong>Gudang NES - BP</strong> pada 07-12-2026 00:00:00 '
	"untuk Sales Invoice I261200123 untuk menyelesaikan transaksi ini."
)


class TestFailureStatus(FrappeTestCase):
	def test_fits_the_field_and_has_no_html(self):
		status = nd6_batch.failure_status(Exception(STOCK_ERROR))
		self.assertLessEqual(len(status), nd6_batch.JOB_STATUS_LENGTH)
		self.assertTrue(status.startswith("Gagal, tidak ada dokumen dibuat: 47.0 unit Item B06116"))
		self.assertNotIn("<", status)

	def test_short_message_is_kept_whole(self):
		self.assertEqual(nd6_batch.failure_status(Exception("Stok kurang")), "Gagal, tidak ada dokumen dibuat: Stok kurang")

	def test_job_writes_the_failure(self):
		doc = MagicMock()
		doc.create_documents.side_effect = Exception(STOCK_ERROR)
		with patch.object(nd6_batch.frappe, "get_doc", return_value=doc), \
			patch.object(nd6_batch.frappe.db, "commit"), patch.object(nd6_batch.frappe.db, "rollback"), \
			patch.object(nd6_batch.frappe, "log_error"):
			nd6_batch.create_documents_job("Import ND6 Sales", "IND6SI-TEST")
		last = doc.db_set.call_args_list[-1].args
		self.assertEqual(last[0], "job_status")
		self.assertTrue(last[1].startswith("Gagal"))
		self.assertLessEqual(len(last[1]), nd6_batch.JOB_STATUS_LENGTH)
