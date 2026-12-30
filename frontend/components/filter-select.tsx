"use client";

import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";

export function FilterSelect({
  label,
  value,
  onChange,
  options,
  all,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: Record<string, string>;
  /** Text for "no filter". Leave out if a choice is always made. */
  all?: string;
}) {
  return (
    <label className="flex flex-col gap-1 text-sm font-medium">
      {label}
      <NativeSelect
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className="bg-card font-normal"
      >
        {all && <NativeSelectOption value="">{all}</NativeSelectOption>}
        {Object.entries(options).map(([key, text]) => (
          <NativeSelectOption key={key} value={key}>
            {text}
          </NativeSelectOption>
        ))}
      </NativeSelect>
    </label>
  );
}
