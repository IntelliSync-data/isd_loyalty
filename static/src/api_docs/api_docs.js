/** @odoo-module **/

import { Component, onWillStart, useState } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const MODEL = "isd.loyalty.api.token";

const VALIDITIES = [
    { value: "30", label: "30 ngày" },
    { value: "90", label: "90 ngày" },
    { value: "365", label: "1 năm" },
    { value: "custom", label: "Tự nhập số ngày" },
    { value: "never", label: "Vô hạn" },
];

const ENDPOINTS = [
    ["POST", "/transactions", "Tạo hoặc cập nhật một giao dịch. Gửi lại bao nhiêu lần cũng được, không tạo trùng"],
    ["GET", "/transactions/{external_ref}", "Xem giao dịch: đã tích điểm chưa, ai nhận. Thêm ?source= nếu lúc tạo có gửi source"],
    ["POST", "/members", "Tạo thành viên, hoặc lấy thành viên đã có (phone, name, email)"],
    ["GET", "/members/{phone}", "Xem điểm của khách. expiring là số điểm hết hạn sớm nhất và ngày cuối còn dùng được (null nếu không có)"],
    ["GET", "/members/{phone}/history", "Lịch sử điểm. Tham số: page, page_size (tối đa 100), type (earn, redeem, adjust, reverse, expire)"],
    ["POST", "/claim", "Tích điểm của một giao dịch cho khách (phone, và claim_code hoặc external_ref)"],
    ["GET", "/rewards", "Danh sách quà còn đổi được. Tham số: branch"],
    ["POST", "/redemptions", "Đổi quà (phone, reward_id, idempotency_key, branch)"],
    ["POST", "/redemptions/{id}/cancel", "Huỷ lần đổi quà, trả lại điểm và số lượng quà (note)"],
];

const FIELDS = [
    ["external_ref", "chuỗi", "Bắt buộc. Mã giao dịch bên hệ thống của bạn"],
    ["amount", "số", "Bắt buộc. Số tiền khách thực trả"],
    ["status", "pending, paid, cancelled", "Bắt buộc. Chỉ paid mới tích được điểm. cancelled sẽ trừ lại điểm đã tích"],
    ["source", "chuỗi", "Tên nguồn, mặc định api. Dùng khi nhiều hệ thống có thể trùng mã"],
    ["date", "ISO 8601 có múi giờ", "Lúc giao dịch, để tính hạn quét giao dịch. Mặc định là bây giờ"],
    ["branch", "chuỗi", "Mã chi nhánh"],
    ["branch_name", "chuỗi", "Tên chi nhánh. Có gửi thì mã chưa có sẽ được tạo, không gửi thì phải tạo trước ở Cấu hình / Chi nhánh"],
    ["phone, name", "chuỗi", "Có số điện thoại thì tích điểm luôn khi đã paid"],
    ["claim_code", "16 đến 64 ký tự", "Tự đặt mã nhận điểm. Phải là mã ngẫu nhiên, không gửi thì Odoo tự tạo"],
];

const ERRORS = [
    [400, "validation_error", "Thiếu hoặc sai tham số, nội dung lỗi nói rõ"],
    [400, "invalid_phone", "Số điện thoại không hợp lệ"],
    [401, "missing_token, unauthorized", "Thiếu token, token sai, hết hạn hoặc đã thu hồi"],
    [404, "member_not_found, transaction_not_found, reward_not_found, branch_not_found", "Không có dữ liệu này"],
    [409, "already_claimed", "Giao dịch đã được tích điểm"],
    [409, "not_paid, claim_expired, transaction_cancelled, no_points", "Giao dịch không tích điểm được"],
    [409, "not_enough_points, out_of_stock, reward_unavailable", "Không đổi quà được"],
    [409, "member_locked", "Thành viên đang bị khoá"],
    [409, "conflict", "Hai yêu cầu giống nhau gửi cùng lúc, gửi lại là được"],
    [500, "server_error", "Lỗi server, gửi lại sau"],
];

function samples(base) {
    return {
        curl: `curl -X POST ${base}/transactions \\
  -H "Authorization: Bearer <TOKEN>" \\
  -H "Content-Type: application/json" \\
  -d '{"external_ref": "12345", "amount": 150000, "status": "paid"}'`,
        python: `import httpx

response = httpx.post(
    "${base}/transactions",
    headers={"Authorization": "Bearer <TOKEN>"},
    json={"external_ref": "12345", "amount": 150000, "status": "paid"},
    timeout=15,
)
result = response.json()
if not result["success"]:
    raise RuntimeError(result["error_code"])
claim_url = result["data"]["claim_url"]  # in thành QR cho khách`,
        js: `const response = await fetch("${base}/transactions", {
    method: "POST",
    headers: {
        Authorization: "Bearer <TOKEN>",
        "Content-Type": "application/json",
    },
    body: JSON.stringify({ external_ref: "12345", amount: 150000, status: "paid" }),
});
const result = await response.json();
if (!result.success) {
    throw new Error(result.error_code);
}
const claimUrl = result.data.claim_url; // in thành QR cho khách`,
    };
}

const TRANSACTION_ANSWER = `{
  "success": true,
  "data": {
    "external_ref": "12345",
    "source": "api",
    "amount": 150000,
    "status": "paid",
    "points": 150,
    "claimed": false,
    "claimed_by": null,
    "claim_until": "2026-12-14T03:30:00Z",
    "claim_code": "q8Zt…",
    "claim_url": "https://…/loyalty/default/c/q8Zt…",
    "date": "2026-12-11T03:30:00Z",
    "branch": null
  }
}`;

const WEBHOOK_BODY = `{
  "event": "points.changed",
  "event_id": 91,
  "program": "default",
  "member": { "phone": "0901234567", "name": "Lan", "balance": 350, "total_earned": 500, "expiring": { "points": 150, "date": "2026-12-21" }, … },
  "move": { "id": 120, "type": "earn", "points": 150, "external_ref": "12345", … }
}`;

const WEBHOOK_CODE = `import hashlib, hmac

@app.post("/loyalty-webhook")
async def loyalty_webhook(request: Request):
    body = await request.body()
    expected = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, request.headers.get("X-Loyalty-Signature", "")):
        raise HTTPException(401)
    event = json.loads(body)
    ...  # bỏ qua nếu event["event_id"] đã xử lý rồi
    return {"ok": True}`;

export class LoyaltyApiDocs extends Component {
    static template = "isd_loyalty.ApiDocs";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.dialog = useService("dialog");
        this.notification = useService("notification");
        this.validities = VALIDITIES;
        this.endpoints = ENDPOINTS;
        this.fields = FIELDS;
        this.errors = ERRORS;
        this.answer = TRANSACTION_ANSWER;
        this.webhookBody = WEBHOOK_BODY;
        this.webhookCode = WEBHOOK_CODE;
        this.sampleTabs = [["curl", "cURL"], ["python", "Python"], ["js", "JavaScript"]];
        this.baseUrl = `${browser.location.origin}/api/loyalty/v1`;
        this.samples = samples(this.baseUrl);
        this.state = useState({
            data: null,
            sample: "curl",
            name: "",
            programId: "",
            validity: "never",
            days: 60,
            newToken: "",
            saving: false,
        });
        onWillStart(async () => {
            await this.load();
            this.state.programId = String(this.state.data.programs[0]?.id || "");
        });
    }

    async load() {
        this.state.data = await this.orm.call(MODEL, "get_docs_data", []);
    }

    stateLabel(state) {
        return { active: "Đang dùng", expired: "Hết hạn", revoked: "Đã thu hồi" }[state];
    }

    async generate() {
        const { name, programId, validity } = this.state;
        const days = validity === "never" ? false : Number(validity === "custom" ? this.state.days : validity);
        if (!name.trim()) {
            this.notification.add("Nhập tên để sau này biết token dùng ở đâu.", { type: "warning" });
            return;
        }
        if (days !== false && !(Number.isInteger(days) && days >= 1 && days <= 3650)) {
            this.notification.add("Số ngày phải từ 1 đến 3650.", { type: "warning" });
            return;
        }
        this.state.saving = true;
        try {
            this.state.newToken = await this.orm.call(MODEL, "generate", [Number(programId), name, days]);
            this.state.name = "";
            await this.load();
        } finally {
            this.state.saving = false;
        }
    }

    revoke(token) {
        this.dialog.add(ConfirmationDialog, {
            title: "Thu hồi token",
            body: `Chỗ nào đang dùng token "${token.name}" sẽ không gọi API được nữa. Không thể hoàn tác.`,
            confirmLabel: "Thu hồi",
            confirm: async () => {
                await this.orm.call(MODEL, "action_revoke", [[token.id]]);
                await this.load();
            },
            cancelLabel: "Huỷ",
            cancel: () => {},
        });
    }

    async copy(text) {
        try {
            await browser.navigator.clipboard.writeText(text);
            this.notification.add("Đã sao chép.", { type: "success" });
        } catch {
            this.notification.add("Trình duyệt không cho sao chép, hãy bôi đen rồi copy.", { type: "warning" });
        }
    }
}

registry.category("actions").add("isd_loyalty.api_docs", LoyaltyApiDocs);
