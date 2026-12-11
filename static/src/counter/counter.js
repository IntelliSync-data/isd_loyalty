/** @odoo-module **/

import { Component, onMounted, onWillStart, useRef, useState } from "@odoo/owl";
import { scanBarcode } from "@web/core/barcode/barcode_dialog";
import { isBarcodeScannerSupported } from "@web/core/barcode/barcode_video_scanner";
import { browser } from "@web/core/browser/browser";
import { ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const MODEL = "isd.loyalty.counter";
const STORE_KEY = "isd_loyalty_counter";

const number = new Intl.NumberFormat("vi-VN");

/** One screen for the staff: scan or type anything, then give points or a gift. */
export class LoyaltyCounter extends Component {
    static template = "isd_loyalty.Counter";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.dialog = useService("dialog");
        this.notification = useService("notification");
        this.searchRef = useRef("search");
        this.canScan = isBarcodeScannerSupported();
        this.state = useState({
            programs: [],
            programId: false,
            branchId: false,
            text: "",
            busy: false,
            error: "",
            member: null,
            newPhone: "",
            newName: "",
            newEmail: "",
            transaction: null,
            amount: "",
            bill: "",
            rewards: [],
        });
        onWillStart(async () => {
            this.state.programs = await this.orm.call(MODEL, "get_setup", []);
            const saved = JSON.parse(browser.localStorage.getItem(STORE_KEY) || "{}");
            const program = this.state.programs.find((p) => p.id === saved.programId) || this.state.programs[0];
            if (program) {
                this.state.programId = program.id;
                this.state.branchId = program.branches.some((b) => b.id === saved.branchId) ? saved.branchId : false;
                await this.loadRewards();
            }
        });
        onMounted(() => this.focus());
    }

    get program() {
        return this.state.programs.find((p) => p.id === this.state.programId);
    }

    get amountPoints() {
        const amount = Number(this.state.amount);
        return amount > 0 ? Math.floor(amount / this.program.amount_per_point) : 0;
    }

    format(value) {
        return number.format(value);
    }

    signed(value) {
        return `${value > 0 ? "+" : "−"}${number.format(Math.abs(value))}`;
    }

    focus() {
        // On a phone the keyboard would cover the screen
        if (!browser.matchMedia("(pointer: coarse)").matches) {
            this.searchRef.el?.focus();
        }
    }

    async call(method, args) {
        this.state.busy = true;
        this.state.error = "";
        try {
            return await this.orm.silent.call(MODEL, method, [this.state.programId, ...args]);
        } catch (error) {
            // A refusal ("not enough points") belongs on the screen; a crash belongs in Odoo's dialog
            if (!error.data?.name?.startsWith("odoo.")) {
                throw error;
            }
            this.state.error = error.data.message;
            return null;
        } finally {
            this.state.busy = false;
        }
    }

    async onProgramChange(ev) {
        this.state.programId = Number(ev.target.value);
        this.state.branchId = false;
        this.reset();
        await this.onSettingsChanged();
    }

    async onBranchChange(ev) {
        this.state.branchId = Number(ev.target.value) || false;
        await this.onSettingsChanged();
    }

    async onSettingsChanged() {
        const { programId, branchId } = this.state;
        browser.localStorage.setItem(STORE_KEY, JSON.stringify({ programId, branchId }));
        await this.loadRewards();
    }

    async loadRewards() {
        this.state.rewards = (await this.call("get_rewards", [this.state.branchId])) || [];
    }

    reset() {
        Object.assign(this.state, {
            text: "", error: "", member: null, newPhone: "", newName: "", newEmail: "", transaction: null, amount: "", bill: "",
        });
        this.focus();
    }

    // ------------------------------------------------------------------ search
    async scan() {
        let code;
        try {
            code = await scanBarcode(this.env);
        } catch (error) {
            this.state.error = error?.message || "Không mở được camera.";
            return;
        }
        if (code) {
            this.state.text = code;
            await this.search();
        }
    }

    async search() {
        const text = this.state.text.trim();
        if (!text) {
            return;
        }
        const found = await this.call("resolve", [text]);
        if (!found) {
            return;
        }
        this.state.text = "";
        if (found.member) {
            this.state.member = found.member;
            this.state.newPhone = this.state.newEmail = "";
        } else if (found.new_phone) {
            this.state.member = null;
            this.state.newPhone = found.new_phone;
            this.state.newName = this.state.newEmail = "";
        } else if (found.transaction) {
            this.state.transaction = found.transaction;
        }
        this.focus();
    }

    async createMember() {
        const { newPhone, newName, newEmail } = this.state;
        const member = await this.call("create_member", [newPhone, newName, newEmail]);
        if (member) {
            this.state.member = member;
            this.state.newPhone = this.state.newEmail = "";
        }
    }

    async saveEmail() {
        const member = await this.call("set_email", [this.state.member.id, this.state.newEmail]);
        if (member) {
            this.state.member = member;
            this.state.newEmail = "";
            this.notification.add("Đã gắn email.", { type: "success" });
        }
    }

    // ------------------------------------------------------------------ points
    async claim() {
        const result = await this.call("claim", [this.state.member.id, this.state.transaction.id]);
        if (result) {
            this.done(result, `Đã cộng ${this.format(result.points)} điểm.`);
            this.state.transaction = null;
        }
    }

    async claimAmount() {
        const { member, amount, bill, branchId } = this.state;
        const result = await this.call("claim_amount", [member.id, Number(amount), bill, branchId]);
        if (result) {
            this.done(result, `Đã cộng ${this.format(result.points)} điểm.`);
            this.state.amount = this.state.bill = "";
        }
    }

    redeem(reward) {
        const { member } = this.state;
        // Made before asking: pressing twice, or sending again after a cut, pays once
        const key = browser.crypto?.randomUUID?.() || `${Date.now()}-${Math.random()}`;
        this.dialog.add(ConfirmationDialog, {
            title: "Đổi quà",
            body: `Đổi "${reward.name}" cho ${member.name || member.phone}, trừ ${this.format(reward.points)} điểm?`,
            confirmLabel: "Đổi quà",
            confirm: async () => {
                const result = await this.call("redeem", [member.id, reward.id, key, this.state.branchId]);
                if (result) {
                    this.done(result, `Đã đổi "${reward.name}".`);
                    await this.loadRewards();
                }
            },
            cancelLabel: "Huỷ",
            cancel: () => {},
        });
    }

    done(result, message) {
        this.state.member = result.member;
        this.notification.add(message, { type: "success" });
    }
}

registry.category("actions").add("isd_loyalty.counter", LoyaltyCounter);
