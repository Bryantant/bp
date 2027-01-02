# Copyright (c) 2026, BP and contributors
# For license information, please see license.txt

from unittest import SkipTest
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase, UnitTestCase

from bp.bp.page.inquiry import inquiry
from bp.bp.page.inquiry.inquiry import (
	_clean_remarks,
	_item_conditions,
	_item_hpp,
	_leaf_warehouses,
	get_balance,
	get_item_detail,
	get_item_options,
	get_price_list,
)


class TestInquiryDescriptionFilter(UnitTestCase):
	def test_every_word_must_match_item_name(self):
		conds, params = _item_conditions({"description": "  milk   choco "}, "sii")
		self.assertEqual(conds, "sii.item_name like %(desc_0)s and sii.item_name like %(desc_1)s")
		self.assertEqual(params, {"desc_0": "%milk%", "desc_1": "%choco%"})

	def test_like_wildcards_are_literal(self):
		_conds, params = _item_conditions({"description": "50%_off"}, "it")
		self.assertEqual(params["desc_0"], "%50\\%\\_off%")

	def test_empty_description_adds_nothing(self):
		self.assertEqual(_item_conditions({"description": "   "}, "it"), ("", {}))


class TestInquiryItemFilter(UnitTestCase):
	def test_several_items(self):
		conds, params = _item_conditions({"item": ["A-1", "", "B-2"]}, "it")
		self.assertEqual(conds, "it.item_code in %(items)s")
		self.assertEqual(params, {"items": ("A-1", "B-2")})

	def test_single_item_still_accepted(self):
		_conds, params = _item_conditions({"item": "A-1"}, "it")
		self.assertEqual(params, {"items": ("A-1",)})


class TestInquiryRemarks(UnitTestCase):
	def test_placeholder_is_blanked(self):
		rows = _clean_remarks(
			[{"remarks": "No Remarks"}, {"remarks": "DI JEMPUT PULAU MAS"}, {"remarks": None}]
		)
		self.assertEqual([r["remarks"] for r in rows], [None, "DI JEMPUT PULAU MAS", None])


class TestInquiryHpp(IntegrationTestCase):
	"""HPP is read from Bin: stock transactions never update Item.valuation_rate."""

	def setUp(self):
		self.company = frappe.get_all("Company", pluck="name", order_by="creation", limit=1)[0]
		self.whs = frappe.get_all(
			"Warehouse", filters={"is_group": 0, "company": self.company}, pluck="name", limit=2
		)
		self.assertEqual(len(self.whs), 2, "needs two leaf warehouses")

	def _item(self, code, valuation_rate=0):
		return frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": code,
				"item_name": code,
				"item_group": frappe.get_all("Item Group", filters={"is_group": 0}, pluck="name", limit=1)[0],
				"stock_uom": "Nos",
				"is_stock_item": 1,
				"valuation_rate": valuation_rate,
			}
		).insert(ignore_permissions=True)

	def _bin(self, item_code, warehouse, qty, rate):
		frappe.get_doc(
			{
				"doctype": "Bin",
				"item_code": item_code,
				"warehouse": warehouse,
				"actual_qty": qty,
				"valuation_rate": rate,
				"stock_value": qty * rate,
			}
		).insert(ignore_permissions=True)

	def test_weighted_average_over_bins_when_item_rate_is_zero(self):
		self._item("_T-HPP-1")
		self._bin("_T-HPP-1", self.whs[0], 10, 100)
		self._bin("_T-HPP-1", self.whs[1], 30, 200)
		# (10 * 100 + 30 * 200) / 40
		self.assertAlmostEqual(_item_hpp(["_T-HPP-1"], self.company)["_T-HPP-1"], 175.0)

	def test_empty_bin_does_not_dilute_the_average(self):
		self._item("_T-HPP-2")
		self._bin("_T-HPP-2", self.whs[0], 10, 100)
		self._bin("_T-HPP-2", self.whs[1], 0, 900)
		self.assertAlmostEqual(_item_hpp(["_T-HPP-2"], self.company)["_T-HPP-2"], 100.0)

	def test_no_stock_falls_back_to_bin_rate_then_item_rate(self):
		self._item("_T-HPP-3")
		self._bin("_T-HPP-3", self.whs[0], 0, 100)
		self._bin("_T-HPP-3", self.whs[1], 0, 300)
		self._item("_T-HPP-4", valuation_rate=55)
		self._item("_T-HPP-5")
		hpp = _item_hpp(["_T-HPP-3", "_T-HPP-4", "_T-HPP-5"], self.company)
		self.assertAlmostEqual(hpp["_T-HPP-3"], 200.0)
		self.assertAlmostEqual(hpp["_T-HPP-4"], 55.0)
		self.assertEqual(hpp["_T-HPP-5"], 0)

	def test_no_items_no_query(self):
		self.assertEqual(_item_hpp([], self.company), {})

	def test_stock_of_another_company_is_left_out(self):
		other = frappe.get_all(
			"Warehouse", filters={"is_group": 0, "company": ("!=", self.company)}, pluck="name", limit=1
		)
		if not other:
			self.skipTest("needs a second company with a warehouse")
		self._item("_T-HPP-6")
		self._bin("_T-HPP-6", self.whs[0], 10, 100)
		self._bin("_T-HPP-6", other[0], 10, 900)
		self.assertAlmostEqual(_item_hpp(["_T-HPP-6"], self.company)["_T-HPP-6"], 100.0)


class TestInquiryRestrictedItems(IntegrationTestCase):
	"""An item with Restrict to Companies shows only for its Allowed Companies."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		companies = frappe.get_all("Company", pluck="name", order_by="creation", limit=2)
		if len(companies) < 2:
			raise SkipTest("needs two companies")
		cls.own, cls.other = companies
		cls._item("_T-RST-SHARED")
		cls._item("_T-RST-OTHER", cls.other)

	@staticmethod
	def _item(code, company=None):
		doc = {
			"doctype": "Item",
			"item_code": code,
			"item_name": code,
			"item_group": frappe.get_all("Item Group", filters={"is_group": 0}, pluck="name", limit=1)[0],
			"stock_uom": "Nos",
			"is_stock_item": 1,
		}
		if company:
			doc.update({"restrict_to_companies": 1, "allowed_companies": [{"company": company}]})
		frappe.get_doc(doc).insert(ignore_permissions=True)
		price_list = frappe.get_all("Price List", {"selling": 1, "enabled": 1}, pluck="name", limit=1)[0]
		frappe.get_doc(
			{"doctype": "Item Price", "item_code": code, "price_list": price_list, "price_list_rate": 10}
		).insert(ignore_permissions=True)

	def _codes(self, method, company):
		return {r["item_code"] for r in method({"company": company, "description": "_T-RST"})["data"]}

	def test_tabs_leave_out_items_of_another_company(self):
		for method in (get_balance, get_price_list):
			self.assertEqual(self._codes(method, self.own), {"_T-RST-SHARED"})
			self.assertEqual(self._codes(method, self.other), {"_T-RST-SHARED", "_T-RST-OTHER"})

	def test_blank_company_is_one_company_and_is_reported(self):
		result = get_balance({"description": "_T-RST"})
		self.assertTrue(result["company"])
		self.assertEqual(
			{r["item_code"] for r in result["data"]}, self._codes(get_balance, result["company"])
		)

	def test_detail_and_item_filter(self):
		self.assertEqual(get_item_detail("_T-RST-OTHER", self.own), {})
		self.assertEqual(get_item_detail("_T-RST-OTHER", self.other)["item_code"], "_T-RST-OTHER")
		for company, expected in (
			(self.own, {"_T-RST-SHARED"}),
			(self.other, {"_T-RST-SHARED", "_T-RST-OTHER"}),
		):
			self.assertEqual({o["value"] for o in get_item_options("_T-RST", company)}, expected)


class TestInquiryWarehouseLimit(IntegrationTestCase):
	def test_only_allowed_warehouses_of_the_company(self):
		company = frappe.get_all("Company", pluck="name", order_by="creation", limit=1)[0]
		every = _leaf_warehouses(company)
		self.assertGreater(len(every), 1, "needs two leaf warehouses")
		with patch.object(inquiry, "allowed_docs", return_value=[every[0]]):
			self.assertEqual(_leaf_warehouses(company), [every[0]])


class TestInquiryBranchItems(IntegrationTestCase):
	"""A user limited to some warehouses sees the items of that branch: old code or stock row."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		if not frappe.db.has_column("Item", "custom_kode_lama"):
			raise SkipTest("needs the field custom_kode_lama on Item")
		cls.company = frappe.get_all("Company", pluck="name", order_by="creation", limit=1)[0]
		parent = frappe.get_all("Warehouse", {"company": cls.company, "is_group": 1}, pluck="name", limit=1)
		cls.own, cls.other = (
			frappe.get_doc(
				{
					"doctype": "Warehouse",
					"warehouse_name": f"{prefix}-GD",
					"company": cls.company,
					"parent_warehouse": parent[0] if parent else None,
				}
			)
			.insert(ignore_permissions=True, ignore_mandatory=True)
			.name
			for prefix in ("TSTA", "TSTB")
		)
		for code, old in (
			("_T-BRN-A", "TSTA:X-1"),
			("_T-BRN-AB", "TSTB:X-2, TSTA:X-2"),
			("_T-BRN-B", "TSTB:X-3"),
			("_T-BRN-STOCK", "TSTB:X-4"),
			("_T-BRN-LONGER", "XTSTA:X-5"),
			("_T-BRN-NONE", None),
		):
			TestInquiryRestrictedItems._item(code)
			frappe.db.set_value("Item", code, "custom_kode_lama", old)
		frappe.get_doc({"doctype": "Bin", "item_code": "_T-BRN-STOCK", "warehouse": cls.own}).insert(
			ignore_permissions=True
		)
		cls.every = {"_T-BRN-A", "_T-BRN-AB", "_T-BRN-B", "_T-BRN-STOCK", "_T-BRN-LONGER", "_T-BRN-NONE"}

	def _codes(self, method, **filters):
		rows = method({"company": self.company, "description": "_T-BRN", **filters})["data"]
		return {r["item_code"] for r in rows}

	def test_only_items_of_the_branch(self):
		expected = {"_T-BRN-A", "_T-BRN-AB", "_T-BRN-STOCK"}
		with patch.object(
			inquiry, "allowed_docs", side_effect=lambda a, _d: [self.own] if a == "Warehouse" else []
		):
			for method in (get_balance, get_price_list):
				self.assertEqual(self._codes(method), expected)
				self.assertEqual(self._codes(method, all_items=1), self.every)
			self.assertEqual({o["value"] for o in get_item_options("_T-BRN", self.company)}, expected)
			self.assertEqual({o["value"] for o in get_item_options("_T-BRN", self.company, 1)}, self.every)

	def test_no_warehouse_limit_shows_every_item(self):
		with patch.object(inquiry, "allowed_docs", return_value=[]):
			self.assertEqual(self._codes(get_balance), self.every)
