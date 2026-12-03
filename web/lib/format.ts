const BN = "০১২৩৪৫৬৭৮৯";

/** 1234567.5 -> "12,34,567.50" (South Asian grouping). */
export function money(v: number | string | null | undefined, opts: { paisa?: boolean } = {}): string {
  const n = Number(v ?? 0);
  const neg = n < 0;
  const abs = Math.abs(n);
  const whole = Math.floor(abs).toString();
  const last3 = whole.slice(-3);
  const rest = whole.slice(0, -3).replace(/\B(?=(\d{2})+(?!\d))/g, ",");
  let s = rest ? `${rest},${last3}` : last3;
  const paisa = Math.round((abs - Math.floor(abs)) * 100);
  if (opts.paisa || paisa) s += "." + String(paisa).padStart(2, "0");
  return (neg ? "−" : "") + s;
}

export const taka = (v: number | string | null | undefined) =>
  Number(v ?? 0) < 0 ? "−৳" + money(Math.abs(Number(v))) : "৳" + money(v);

export const bnDigits = (s: string) => s.replace(/\d/g, (d) => BN[Number(d)]);

export const TYPE_LABEL: Record<string, string> = {
  sale: "বিক্রি", purchase: "মাল ক্রয়", expense: "খরচ", receipt: "বাকি আদায়", payment: "দেনা পরিশোধ",
  capital: "মূলধন", drawing: "উত্তোলন", other_income: "অন্যান্য আয়", transfer: "স্থানান্তর",
  sales_return: "বিক্রয় ফেরত", purchase_return: "ক্রয় ফেরত", loan_received: "ঋণ গ্রহণ", loan_repayment: "ঋণ পরিশোধ",
  asset_purchase: "সম্পদ ক্রয়", vat_payment: "ভ্যাট জমা",
  manual: "জার্নাল ভাউচার", opening: "প্রারম্ভিক জের", stock_count: "মজুদ গণনা", depreciation: "অবচয়", closing: "বছর শেষের সমাপনী",
  closing_reversal: "সমাপনী বাতিল", reversal: "রিভার্সাল", unknown: "অজানা",
};

export const EXTRA_LABEL: Record<string, string> = { discount: "ছাড়", vat: "ভ্যাট", interest: "সুদ", fee: "চার্জ" };
// Which secondary amounts each transaction type can carry (fee: any type paid from a money account).
export const EXTRAS_FOR: Record<string, string[]> = {
  receipt: ["discount", "fee"], payment: ["discount", "fee"], sale: ["vat", "fee"], loan_repayment: ["interest", "fee"],
};

export const METHOD_LABEL: Record<string, string> = {
  cash: "ক্যাশ", bank: "ব্যাংক", bkash: "বিকাশ", nagad: "নগদ", rocket: "রকেট", credit: "বাকি",
};

export const ROLE_LABEL: Record<string, string> = {
  cash: "Cash in Hand", bank: "Bank", bkash: "bKash", nagad: "Nagad", rocket: "Rocket", ar: "Accounts Receivable",
  ap: "Accounts Payable", sales: "Sales", purchases: "Purchases", capital: "Owner's Capital",
  sales_returns: "Sales Returns", purchase_returns: "Purchase Returns", stock_adjustment: "Stock Adjustment",
  discount_allowed: "Discount Allowed", discount_received: "Discount Received", fixed_assets: "Furniture & Equipment",
  accum_depreciation: "Accumulated Depreciation", depreciation: "Depreciation", loan: "Loan Payable",
  vat_payable: "VAT Payable", retained: "Retained Earnings", "expense:interest": "Interest Expense",
  drawings: "Owner's Drawings", other_income: "Other Income", inventory: "Inventory",
  "expense:salary": "Salary & Wages", "expense:rent": "Rent", "expense:utilities": "Utilities",
  "expense:transport": "Transport", "expense:marketing": "Marketing", "expense:telecom": "Mobile & Internet",
  "expense:repairs": "Repairs", "expense:charges": "Bank & MFS Charges", "expense:misc": "Miscellaneous",
};

export const INCOMING = new Set(["sale", "receipt", "capital", "other_income", "loan_received", "purchase_return"]);

export function dateLabel(iso: string): string {
  const d = new Date(iso + (iso.length === 10 ? "T00:00:00" : ""));
  return d.toLocaleDateString("en-GB", { day: "numeric", month: "short" });
}
