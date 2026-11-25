"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";

export default function CommoditySelect({ commodities, value }) {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();

  // The URL param may name a commodity that exists upstream (e.g. futures-only)
  // but is absent from the mandi-price list; keep it selectable.
  const options = value && !commodities.includes(value) ? [value, ...commodities] : commodities;

  function onChange(e) {
    const params = new URLSearchParams(searchParams.toString());
    params.set("commodity", e.target.value);
    router.push(`${pathname}?${params.toString()}`);
  }

  return (
    <label style={{ display: "inline-flex", gap: 8, alignItems: "center", margin: "8px 0" }}>
      Commodity
      <select value={value} onChange={onChange}>
        {options.map((c) => (
          <option key={c} value={c}>
            {c}
          </option>
        ))}
      </select>
    </label>
  );
}
