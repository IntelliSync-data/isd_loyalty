/** @odoo-module **/

import { registry } from "@web/core/registry";

registry.category("web_tour.tours").add("isd_loyalty_counter", {
    steps: () => [
        { trigger: ".o_isd_ly_search input", run: "edit 1001" },
        { trigger: ".o_isd_ly_search button[type=submit]", run: "click" },
        { trigger: ".o_isd_ly_transaction:contains(+150)" },
        { trigger: ".o_isd_ly_search input", run: "edit 0901234567" },
        { trigger: ".o_isd_ly_search button[type=submit]", run: "click" },
        { trigger: ".o_isd_ly_member:contains(Lan)" },
        { trigger: ".o_isd_ly_claim", run: "click" },
        { trigger: ".o_isd_ly_member .o_isd_ly_points:contains(150)" },
        { trigger: ".o_isd_ly_amount", run: "edit 40000" },
        { trigger: "button:contains(Tích 40 điểm)", run: "click" },
        { trigger: ".o_isd_ly_member .o_isd_ly_points:contains(190)" },
        { trigger: ".o_isd_ly_reward:contains(Móc khoá)", run: "click" },
        { trigger: ".modal button:contains(Đổi quà)", run: "click" },
        { trigger: ".o_isd_ly_member .o_isd_ly_points:contains(90)" },
        { trigger: ".o_isd_ly_reward:disabled:contains(Còn 1)" },
        { trigger: ".o_isd_ly_search input", run: "edit khong-co" },
        { trigger: ".o_isd_ly_search button[type=submit]", run: "click" },
        { trigger: ".o_isd_ly_error" },
        { trigger: ".o_isd_ly_reset", run: "click" },
        { trigger: ".o_isd_ly_page:not(:has(.o_isd_ly_member))" },
    ],
});

registry.category("web_tour.tours").add("isd_loyalty_api_docs", {
    steps: () => [
        { trigger: "#isd_ly_name", run: "edit Portal" },
        { trigger: ".o_isd_ly_generate", run: "click" },
        { trigger: ".o_isd_ly_new_token code:contains(isdly_)" },
        { trigger: ".nav-link:contains(Python)", run: "click" },
        { trigger: "pre:contains(httpx)" },
        { trigger: "tr:contains(Portal) button:contains(Thu hồi)", run: "click" },
        { trigger: ".modal button:contains(Thu hồi)", run: "click" },
        { trigger: "tr:contains(Portal):contains(Đã thu hồi)" },
    ],
});
