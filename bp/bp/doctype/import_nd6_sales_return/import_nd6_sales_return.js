// Import ND6 Sales Return (HT-238). The rows are a staging table: "Baca File" (a save) reads the ND6 export, the user fills
// Customer / Sales Person where the master gave none, and every save checks the rows again.
// Shared by Import ND6 Sales and Import ND6 Purchase; kept in each form script so no app bundle or hook is needed.
window.bp_nd6 = window.bp_nd6 || {
	refresh(frm) {
		// rows come from the file only
		frm.set_df_property("rows", "cannot_add_rows", true);
		frm.set_df_property("rows", "cannot_delete_rows", true);
		frm.set_df_property("read_button", "hidden", frm.doc.docstatus !== 0);
		frm.set_intro("");
		if (frm.doc.docstatus === 0 && frm.doc.rows && frm.doc.rows.length) {
			const count = (s) => frm.doc.rows.filter((r) => r.status === s).length;
			const parts = ["Baru", "Sudah ada", "Berubah di ND6", "Dilewati", "Ditahan"]
				.map((s) => [s, count(s)])
				.filter(([, n]) => n)
				.map(([s, n]) => `${s}: ${n}`);
			const held = count("Ditahan");
			frm.set_intro(
				parts.join(" · ") +
					(held ? ". " + __("Lengkapi baris Ditahan lalu Save untuk cek ulang.") : ". " + __("Siap di-submit.")),
				held ? "orange" : "blue"
			);
		}
		if (frm.doc.docstatus === 1 && /^(Antre|Berjalan)/.test(frm.doc.job_status || "")) {
			setTimeout(() => frm.reload_doc(), 5000);
		}
	},

	read_file(frm) {
		if (!frm.doc.file) {
			frappe.msgprint(__("Lampirkan file export ND6 dulu."));
			return;
		}
		frm.save();
	},

	// a value picked for one ND6 code fills the other rows of that code still to be imported (Ditahan / Baru) and empty
	fill_same(frm, cdt, cdn, code_field, value_field) {
		const row = locals[cdt][cdn];
		if (!row[value_field] || !row[code_field]) return;
		let filled = 0;
		(frm.doc.rows || []).forEach((r) => {
			if (
				r.name !== row.name &&
				["Ditahan", "Baru"].includes(r.status) &&
				r[code_field] === row[code_field] &&
				!r[value_field]
			) {
				frappe.model.set_value(r.doctype, r.name, value_field, row[value_field]);
				filled++;
			}
		});
		if (filled) {
			frappe.show_alert({
				message: __("{0} baris lain dengan {1} ikut diisi. Save untuk cek ulang.", [filled, row[code_field]]),
				indicator: "blue",
			});
		}
	},
};

frappe.ui.form.on("Import ND6 Sales Return", {
	setup(frm) {
		frm.set_query("customer", "rows", () => ({ filters: { disabled: 0 } }));
		frm.set_query("sales_person", "rows", () => ({ filters: { enabled: 1, is_group: 0 } }));
	},
	refresh(frm) {
		bp_nd6.refresh(frm);
	},
	read_button(frm) {
		bp_nd6.read_file(frm);
	},
});

frappe.ui.form.on("Import ND6 Sales Return Row", {
	customer(frm, cdt, cdn) {
		bp_nd6.fill_same(frm, cdt, cdn, "customer_code", "customer");
	},
	sales_person(frm, cdt, cdn) {
		bp_nd6.fill_same(frm, cdt, cdn, "salesman_code", "sales_person");
	},
});
