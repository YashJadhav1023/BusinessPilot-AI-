import { Field } from "@/components/ui";
import { CUSTOMER_FIELDS, type CustomerForm } from "./customerFields";

export function CustomerFormFields({
  form,
  onChange,
}: {
  form: CustomerForm;
  onChange: (form: CustomerForm) => void;
}) {
  return (
    <div className="form-grid">
      {CUSTOMER_FIELDS.map(([key, label]) => (
        <Field key={key} label={key === "company_name" ? `${label} *` : label}>
          <input
            required={key === "company_name"}
            type={key === "email" ? "email" : key === "phone" ? "tel" : "text"}
            value={form[key]}
            onChange={(e) => onChange({ ...form, [key]: e.target.value })}
          />
        </Field>
      ))}
      <div className="wide">
        <Field label="Notes">
          <textarea value={form.notes} onChange={(e) => onChange({ ...form, notes: e.target.value })} />
        </Field>
      </div>
    </div>
  );
}
