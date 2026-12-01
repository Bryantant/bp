// Import ND6 Product (HT-238): every save re-reads the master and usage files, so "Baca File" is a save.
frappe.ui.form.on("Import ND6 Product", {
	refresh(frm) {
		// rows come from the files only
		frm.set_df_property("rows", "cannot_add_rows", true);
		frm.set_df_property("rows", "cannot_delete_rows", true);
		frm.set_df_property("read_button", "hidden", frm.doc.docstatus !== 0);
		frm.set_intro("");
		if (frm.doc.docstatus === 0 && frm.doc.rows && frm.doc.rows.length) {
			const count = (s) => frm.doc.rows.filter((r) => r.status === s).length;
			const parts = ["Baru", "Sudah ada", "Ditahan"]
				.map((s) => [s, count(s)])
				.filter(([, n]) => n)
				.map(([s, n]) => `${s}: ${n}`);
			frm.set_intro(parts.join(" · "), count("Ditahan") ? "orange" : "blue");
		}
	},

	read_button(frm) {
		if (!frm.doc.file) {
			frappe.msgprint(__("Lampirkan File Master Produk ND6 (nd6-product.txt) dulu."));
			return;
		}
		frm.save();
	},
});
