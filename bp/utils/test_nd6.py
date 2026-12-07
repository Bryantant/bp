# Unit tests for bp.utils.nd6: file reading and the ND6 to ERP arithmetic (lines taken from BP's Nov 2026 files).

from datetime import date

from frappe.tests.utils import FrappeTestCase

from bp.utils import nd6

SALES_HEADER = (
	"﻿ND6TRAN|salesinvoice|attribute|salesmanID|salesorderNumber|salesorderDate|invoiceNumber|invoiceDate|term|"
	"soldtoCustomerID|senttoCustomerID|invoicedtoCustomerID|customerPO|sellingType|documentType|cashPayment|"
	"giroPayment|giroNumber|giroBank|giroDue|adjustmentAmount|discount1|discount2|discount3|tax1|tax2|tax3|"
	"productCode|productvarianCode|qtySold|qtyFreeGood|sellingPrice|lineDiscount1|lineDiscount2|lineDiscount3|"
	"lineDiscount4|lineDiscount5|companyID|branchID|divisionID|warehouseID|barcodeList|isSKU|||||||"
)
SALES_LINE = (
	"ND6TRAN|salesinvoice|value|B2B001|SO261108751|2026-11-02|I261100037|2026-11-02|0|17CDDK1082|17CDDK1082|"
	"17CDDK1082|PO-26-10-0394.|TO||0.0|0.0||||0.0|0.0|0.0|0.0|0.0|0.0|0.0|8109004|-|{qty}|0|264910.00|0.0|{d2}|{d3}|"
	"0.0|0.0|NS6031090001882|1544513393835|1544582695293|STNDRNDI|08850124003133|N|||||||"
)
STOCK_CSV = (
	"DISTRIBUTOR,BRANCH,WAREHOUSE,DATE,PRODUCT_CODE,PRINCIPAL_PRODUCT_CODE,PRODUCT_NAME,VARIAN,PGLEVEL1,PGLEVEL2,"
	"PGLEVEL3,VENDOR,TOTALSTOCK_IN_CASE,TOTALSTOCK_IN_PCS,STOCK_IN_UOM1,STOCK_IN_UOM2,STOCK_IN_UOM3,STOCK_IN_UOM4,"
	"RPP_CASES,WEEK_COVER,BUFFERSTOCK_CASES,TONNAGE,UOM1,UOM2,UOM3,UOM4,ISIUOM1,ISIUOM2,ISIUOM3,BUYING_PRICE,"
	"STOCKVALUE@BUYING,SELLING_PRICE,STOCKVALUE@SELLING^"
	"PT. BESTINDO PERSADA,BATAM,GUDANG AGEING,31-10-2026,12578545,12578545,MILO Choco Biscuit (24x96g) ID ,STANDARD,"
	"ID/CONFECTIONERY,a,b,PT. NESTLE INDONESIA,0.13.0,13,0,13,0,0,0.75,0.00,1.50,0.001,CS,PCS,PCS,PCS,24,1,1,"
	"184865.00,100135.21,184865.00,100135.21^"
	"PT. BESTINDO PERSADA,BATAM,GUDANG STANDARD NESTLE,31-10-2026,12578545,12578545,MILO Choco Biscuit (24x96g) ID ,"
	"STANDARD,ID/CONFECTIONERY,a,b,PT. NESTLE INDONESIA,1.0.0,24,1,0,0,0,0,0,0,0,CS,PCS,PCS,PCS,24,1,1,"
	"184865.00,184865.00,184865.00,184865.00^"
	"PT. BESTINDO PERSADA,BATAM,GUDANG STANDARD NESTLE,31-10-2026,12102642,12102642,KITKAT 4F,STANDARD,"
	"ID/CONFECTIONERY,a,b,PT. NESTLE INDONESIA,3.0.30,1830,3,0,30,0,0,0,0,0,CS,DSP,PCS,PCS,600,60,1,"
	"590354.00,1.00,1.00,1.00\n"
)

MASTER_TXT = (
	'ND6DATA|productmaster|attribute|companyID|productCode|principalProductCode|productName|productPackaging|productDescription|divisionID|pgLevel1ID|pgLevel2ID|pgLevel3ID|vendorID|brandID|productCategoryID|uom1|uom2|uom3|uom4|conversion1to4|conversion2to4|conversion3to4|marketLaunchDate|weightPerUnit|volumePerUnit|caseWidth|caseHeight|caseDepth|caseWeight|barcodeListForUom1|barcodeListForUom2|barcodeListForUom3|barcodeListForUom4|isProductWithVarian|isProductWithBatch|isInventoryItem|isFreeGoodItem|isEmbalaceItem|isTax1Applied|isTax2Applied|isTax3Applied|isTaxSubsidized|productClass|productStatus|reportColumnHeader1|reportColumnHeader2|productSortSequence|additionalMargin|minQtyPerLines|isAllocatedItem|isNoPurchaseReturn|isNoSalesReturn|allowSellUnderCost|allowEditPrice|isNoRegularDiscount|minStockLevel|maxStockLevel|bufferStockLevel|weekRPPOB|sellingPriceUom1|buyingPriceUom1|productPoint|farmalkesID|farmalkesDesc|priceBasedOnKilo|pricePerKilo|productCodeBottle|productCodeCrate|AlternateProductName|AlternateProductPackaging|grossMargin|dryWeightPerUnit|glossWeightPerUnit|isAssemblyItem|pgLevel4ID|pgLevel5ID|pgLevel6ID|NetWeightPerCase|isConsigmentItem|coretaxRef|End' "\r\n"
	'ND6DATA|productmaster|value|NS6031090001882|12102642|12102642|NESCAFE CLASSIC Sac+Bag Era 10(60x2g)||NESCAFE CLASSIC Sac+Bag Era 10(60x2g) |1544582695293|IDB|IDBB1|IDBB1B101|NDI|R000171|STANDARD|CS|DSP|PCS|PCS|600|60|1|2025-03-01 |2|8.55|0.346|0.187|0.246|1.2|8992696404847||8992696419155||N|Y|Y|N|N|Y|N|N|N|2|A|0|0|9000|0|1|N|N|N|N|N|N|0|0|2|13|625375.00|590354.00|0|||N|0.0|||NESCAFE CLASSIC Sac+Bag Era 10(60x2g)||5.6|2.0|2.0|N|IDBB1B101|IDBB1B101|IDBB1B101|1200.0|N||End' "\r\n"
	'ND6DATA|productmaster|value|NS6031090001882|12599971|12599971|NESCAFE Ice Roast Ori SICh 30(10x2g) ID||NESCAFE Ice Roast Ori SICh 30(10x2g) ID|1544582695293|IDB|IDBB2|IDBB2B201|NDI|R000171|STANDARD|CS|PCS|PCS|PCS|30|1|1|2025-03-01 |20|8.55|0.384|0.263|0.284|7.68|08992696527171||8992696527164||N|Y|Y|N|N|Y|N|N|N|1|A|0|0|10000|0|1|N|N|N|N|N|N|0|0|2|13|320663.00|320663.00|0|||N|0.0|||NESCAFE Ice Roast Ori SICh 30(10x2g) ID||0.0|20.0|20.0|N|IDBB2B201|IDBB2B201|IDBB2B201|600.0|N||End' "\r\n"
	'ND6DATA|productmaster|value|NS6031090001882|9990001|9990001|NESCAFE Ice Roast Ori SICh 30(10x2g) ID||NESCAFE Ice Roast Ori SICh 30(10x2g) ID|1544582695293|IDB|IDBB2|IDBB2B201|NDI|R000171|STANDARD|BOX|KGM|KGM|KGM|5|1|1|2025-03-01 |20|8.55|0.384|0.263|0.284|7.68|08992696527171||8992696527164||N|Y|Y|N|N|Y|N|N|N|1|D|0|0|10000|0|1|N|N|N|N|N|N|0|0|2|13|320663.00|320663.00|0|||N|0.0|||NESCAFE Ice Roast Ori SICh 30(10x2g) ID||0.0|20.0|20.0|N|IDBB2B201|IDBB2B201|IDBB2B201|600.0|N||End' "\r\n"
)


class TestND6Files(FrappeTestCase):
	def test_reads_sales_export_with_bom_and_crlf(self):
		text = SALES_HEADER + "\r\n" + SALES_LINE.format(qty=6000, d2="3.0", d3="1.0") + "\r\n"
		kind, rows = nd6.read_export(text.encode("utf-8"))
		self.assertEqual(kind, "salesinvoice")
		self.assertEqual(len(rows), 1)
		self.assertEqual(rows[0]["invoiceNumber"], "I261100037")
		self.assertEqual(rows[0]["productCode"], "8109004")

	def test_reads_records_separated_by_caret(self):
		text = SALES_HEADER + "^" + SALES_LINE.format(qty=6000, d2="0", d3="0") + "^"
		kind, rows = nd6.read_export(text)
		self.assertEqual((kind, len(rows)), ("salesinvoice", 1))

	def test_rejects_other_files(self):
		with self.assertRaises(nd6.ND6FileError):
			nd6.read_export("Invoice Number,CustomerID\nI1,C1\n")

	def test_rejects_missing_columns(self):
		with self.assertRaises(nd6.ND6FileError):
			nd6.read_export("ND6TRAN|salesinvoice|attribute|invoiceNumber\nND6TRAN|salesinvoice|value|I1\n")

	def test_product_master_export(self):
		kind, rows = nd6.read_export(MASTER_TXT.encode())
		self.assertEqual(kind, "productmaster")
		products = nd6.products_from_master(rows)
		sachet = products["12102642"]
		self.assertEqual(sachet["uoms"], [("PCS", 1.0), ("CTN", 600.0), ("DSP", 60.0)])
		self.assertEqual(sachet["case_factor"], 600.0)
		self.assertEqual(sachet["buying_price"], 590354.0)
		self.assertEqual((sachet["status"], sachet["group"], sachet["problems"]), ("A", "IDB", []))
		self.assertEqual(products["12599971"]["uoms"], [("PCS", 1.0), ("CTN", 30.0)])
		odd = products["9990001"]
		self.assertEqual(odd["status"], "D")
		self.assertEqual(odd["problems"], ["satuan terkecil KGM, bukan PCS", "satuan harga (uom1) BOX, bukan CS",
			"satuan BOX belum dipetakan"])

	def test_stock_csv_gives_product_master(self):
		kind, rows = nd6.read_export(STOCK_CSV)
		self.assertEqual(kind, "stock")
		products = nd6.products_from_stock(rows)
		milo = products["12578545"]
		self.assertEqual(milo["name"], "MILO Choco Biscuit (24x96g) ID")
		self.assertEqual(milo["qty_pcs"], 37)  # 13 + 24 over two ND6 warehouses
		self.assertEqual(milo["uoms"], [("PCS", 1.0), ("CTN", 24.0)])
		self.assertEqual(milo["date"], date(2026, 10, 31))
		kitkat = products["12102642"]
		self.assertEqual(kitkat["uoms"], [("PCS", 1.0), ("CTN", 600.0), ("DSP", 60.0)])
		self.assertEqual(kitkat["case_factor"], 600)


class TestND6Lines(FrappeTestCase):
	def _sales_row(self, qty, d2=0, d3=0):
		_kind, rows = nd6.read_export(SALES_HEADER + "\n" + SALES_LINE.format(qty=qty, d2=d2, d3=d3))
		return rows[0]

	def test_whole_cases_go_in_ctn_at_the_case_price(self):
		line = nd6.sales_line(self._sales_row(6000, 3.0, 1.0), case_factor=30)
		self.assertEqual((line["uom"], line["qty"], line["conversion_factor"]), ("CTN", 200, 30))
		self.assertEqual(line["price_list_rate"], 264910)
		# 264910 less 3% = 256962.70, less 1% = 254393.07 (each step rounded like the bp cascading discount)
		self.assertEqual(line["rate"], 254393.07)
		self.assertAlmostEqual(line["amount"], line["nd_amount"], delta=1)

	def test_loose_pieces_go_in_pcs(self):
		line = nd6.sales_line(self._sales_row(45), case_factor=30)
		self.assertEqual((line["uom"], line["qty"], line["conversion_factor"]), ("PCS", 45, 1))
		self.assertEqual(line["price_list_rate"], 8830.33)

	def test_zero_qty_line_carries_no_goods(self):
		self.assertIsNone(nd6.sales_line(self._sales_row(0), case_factor=30))

	def test_unsupported_sales_fields_are_reported(self):
		row = self._sales_row(30)
		self.assertEqual(nd6.unsupported_sales(row), [])
		row["qtyFreeGood"] = "6"
		row["tax1"] = "11"
		self.assertEqual(len(nd6.unsupported_sales(row)), 2)

	def test_third_discount_goes_to_discount_2_amount(self):
		# I261200207 (7 Dec 2026): CARNATION 12608313, 320 PCS = 20 CTN of 16, 423855 per case, less 15%, 2.5%, 4.78%
		row = self._sales_row(320, 15.0, 2.5)
		row["sellingPrice"] = "423855.00"
		row["lineDiscount4"] = "4.78"
		self.assertEqual(nd6.unsupported_sales(row), [])
		line = nd6.sales_line(row, case_factor=16)
		self.assertEqual((line["uom"], line["qty"]), ("CTN", 20))
		self.assertEqual((line["discount1_percentage"], line["discount2_percentage"]), (15, 2.5))
		# 423855 less 15% = 360276.75, less 2.5% = 351269.83, 4.78% of that = 16790.70
		self.assertEqual(line["discount2_amount"], 16790.7)
		self.assertEqual(line["rate"], 334479.13)
		self.assertAlmostEqual(line["nd_amount"], 6689582.67, delta=0.01)
		self.assertLessEqual(abs(line["amount"] - line["nd_amount"]), line["max_rounding"])
		# the bp cascading discount the Sales Invoice runs on save gives the same rate
		from bp.utils.cascading_discount import calculate_cascading_discount

		result = calculate_cascading_discount(423855, 15, 0, 2.5, line["discount2_amount"])
		self.assertEqual(result["rate"], line["rate"])

	def test_return_takes_the_third_discount_too(self):
		row = {
			"qtyReturn": "16",
			"sellingPrice": "423855.00",
			"lineDiscount2": "15.0",
			"lineDiscount3": "2.5",
			"lineDiscount4": "4.78",
		}
		line = nd6.return_line(row, case_factor=16)
		self.assertEqual((line["uom"], line["qty"]), ("PCS", 16))
		self.assertGreater(line["discount2_amount"], 0)
		self.assertLessEqual(abs(line["amount"] - line["nd_amount"]), line["max_rounding"])

	def test_lines_without_a_third_discount_are_unchanged(self):
		line = nd6.sales_line(self._sales_row(6000, 3.0, 1.0), case_factor=30)
		self.assertEqual(line["discount2_amount"], 0)
		self.assertEqual(line["rate"], 254393.07)
		self.assertAlmostEqual(line["max_rounding"], nd6.max_rounding(200))

	def test_purchase_discount_is_rupiah_for_the_line(self):
		# GRN261100246: 1600 PCS, 8 per case, 391350 per case, less Rp 4,774,720 = Rp 73,495,280 (PI-26110050)
		row = {"qtyPurchase": "1600", "buyingPrice": "391350.00", "lineDiscount1": "4774720.00", "qtyFreeGood": "0"}
		line = nd6.purchase_line(row, case_factor=8)
		self.assertEqual((line["uom"], line["qty"]), ("CTN", 200))
		self.assertEqual(line["nd_amount"], 73495280)
		self.assertEqual(line["amount"], 73495280)
		self.assertEqual(line["rate"], 367476.4)

	def test_rounding_allowance_grows_with_quantity(self):
		self.assertAlmostEqual(nd6.max_rounding(200), 1.005)
		self.assertAlmostEqual(nd6.max_rounding(1), 0.01)
