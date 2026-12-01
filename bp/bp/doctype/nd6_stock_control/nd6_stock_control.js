// ND6 Stock Control (HT-238): every save re-reads the attached Export Stock Akhir and compares it with ERP stock.
frappe.ui.form.on("ND6 Stock Control", {
	refresh(frm) {
		// rows come from the file only
		frm.set_df_property("rows", "cannot_add_rows", true);
		frm.set_df_property("rows", "cannot_delete_rows", true);
		frm.set_intro("");
		if (frm.doc.rows && frm.doc.rows.length) {
			frm.set_intro(
				`Cocok: ${frm.doc.total_match || 0} · Selisih: ${frm.doc.total_diff || 0}`,
				frm.doc.total_diff ? "orange" : "green"
			);
		}
	},

	read_button(frm) {
		if (!frm.doc.file) {
			frappe.msgprint(__("Lampirkan file Export Stock Akhir ND6 dulu."));
			return;
		}
		frm.save();
	},
});
