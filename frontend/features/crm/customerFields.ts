import type { Customer } from "@/lib/types";

export const CUSTOMER_FIELDS = [
  ["company_name", "Company name"],
  ["contact_name", "Contact name"],
  ["phone", "Phone"],
  ["email", "Email"],
  ["city", "City"],
  ["state", "State"],
  ["pin_code", "PIN code"],
  ["business_type", "Business type"],
  ["source", "Source"],
] as const;

export type CustomerForm = Record<(typeof CUSTOMER_FIELDS)[number][0] | "notes", string>;

export const EMPTY_CUSTOMER: CustomerForm = {
  company_name: "",
  contact_name: "",
  phone: "",
  email: "",
  city: "",
  state: "",
  pin_code: "",
  business_type: "",
  source: "manual",
  notes: "",
};

export function customerToForm(c: Customer): CustomerForm {
  return {
    company_name: c.company_name,
    contact_name: c.contact_name ?? "",
    phone: c.phone ?? "",
    email: c.email ?? "",
    city: c.city ?? "",
    state: c.state ?? "",
    pin_code: c.pin_code ?? "",
    business_type: c.business_type ?? "",
    source: c.source ?? "",
    notes: c.notes ?? "",
  };
}
