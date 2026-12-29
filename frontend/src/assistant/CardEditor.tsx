import { useId, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { Card, Field, UpdateCard } from "./types";

function DraftField({ field, value, change, today }: {
  field: Field; value: string; change: (value: string) => void; today: string;
}) {
  const id = useId();
  if (field.key === "record_id" && field.type === "select") {
    return <fieldset className="col-span-full grid min-w-0 gap-2">
      <legend className="mb-2 font-medium">{field.label}</legend>
      {field.options?.filter(option => option.value).map(option => <label key={option.value}
        className="flex min-h-11 cursor-pointer items-center gap-2 rounded-lg border px-3 py-2 has-checked:border-primary has-checked:bg-accent">
        <input className="size-4 shrink-0 accent-primary" type="radio" name={id} value={option.value}
          checked={value === option.value} onChange={() => change(option.value)} />
        <span className="whitespace-pre-wrap">{option.label}</span>
      </label>)}
    </fieldset>;
  }
  const numeric = field.type === "amount" || field.type === "count";
  const invalid = numeric && value !== "" && !/^\d+$/.test(value);
  const inputProps = { value, "aria-label": field.label, "aria-required": field.required };
  return <label className={"grid min-w-0 content-start gap-1.5 " + (field.type === "text" ? "col-span-full" : "")}>
    <span className="text-[13px] font-medium">{field.label}{field.required && <span aria-hidden className="ml-1 text-destructive">*</span>}</span>
    {field.type === "select"
      ? <select {...inputProps} className="w-full truncate border px-2" onChange={event => change(event.target.value)}>
        {!field.options?.some(option => option.value === "") && !value && <option value="">请选择</option>}
        {field.options?.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
      </select>
      : field.type === "text"
        ? <textarea {...inputProps} rows={2} maxLength={2000} className="w-full resize-y border px-3 py-2" onChange={event => change(event.target.value)} />
        : <Input {...inputProps} type={field.type === "date" ? "date" : "text"}
          inputMode={numeric ? "numeric" : undefined} max={field.type === "date" ? today : undefined}
          aria-invalid={invalid} onChange={event => change(event.target.value)} />}
    {invalid && <span className="text-xs text-destructive" role="alert">请填写非负整数</span>}
  </label>;
}

export function CardEditor({ card, today, update, disabled, cancel }: {
  card: Card; today: string; update: UpdateCard; disabled: boolean; cancel: () => void;
}) {
  const [values, setValues] = useState(() => Object.fromEntries(card.fields.map(field => [field.key, field.value])));
  const changed = card.fields.filter(field => values[field.key] !== field.value);
  const valid = changed.length > 0 && changed.every(field => !["amount", "count"].includes(field.type)
    || /^\d*$/.test(values[field.key]));
  return <form className="grid min-w-0 gap-3" onSubmit={event => {
    event.preventDefault();
    if (!valid || disabled) return;
    void update(card, "edit", Object.fromEntries(changed.map(field => [field.key, values[field.key]])));
  }}>
    <fieldset disabled={disabled} className="grid min-w-0 gap-3 sm:grid-cols-2">
      {card.fields.map(field => <DraftField key={field.key} field={field} value={values[field.key]} today={today}
        change={value => setValues(prev => ({ ...prev, [field.key]: value }))} />)}
    </fieldset>
    <p className="text-xs text-muted-foreground">仅更新草稿，核对新预览并确认后才会生效。</p>
    <div className="flex flex-wrap justify-end gap-2">
      {card.status === "incomplete"
        ? <Button type="button" variant="ghost" disabled={disabled} onClick={() => void update(card, "skip")}>跳过</Button>
        : <Button type="button" variant="outline" disabled={disabled} onClick={cancel}>取消编辑</Button>}
      <Button type="submit" disabled={!valid || disabled}>更新预览</Button>
    </div>
  </form>;
}
