"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";

/** Filters and page number, kept in the address so Back, reload and links work. */
export function useUrlFilters() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();

  function update(changes: Record<string, string>) {
    const next = new URLSearchParams(params);
    // A changed filter starts again from the first page.
    if (!("page" in changes)) next.delete("page");
    for (const [name, value] of Object.entries(changes)) {
      if (value) next.set(name, value);
      else next.delete(name);
    }
    const query = next.toString();
    router.push(query ? `${pathname}?${query}` : pathname, { scroll: false });
  }

  return {
    get: (name: string) => params.get(name) ?? "",
    update,
    clear: () => router.push(pathname, { scroll: false }),
  };
}

/** Build "/path?a=1", leaving out empty values. */
export function withQuery(path: string, values: Record<string, string>) {
  const query = new URLSearchParams(
    Object.entries(values).filter(([, value]) => value),
  ).toString();
  return query ? `${path}?${query}` : path;
}
