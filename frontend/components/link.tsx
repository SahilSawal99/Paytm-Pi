"use client";

import NextLink from "next/link";
import { useState } from "react";

/**
 * A link that loads its page as soon as someone points at it, so it opens at once.
 *
 * Next.js would load a part of every linked page in advance instead. For a list, that is two
 * requests for each row, and the click still has to wait for the rest.
 */
export function Link({
  onMouseEnter,
  onTouchStart,
  onFocus,
  ...props
}: Omit<React.ComponentProps<typeof NextLink>, "prefetch">) {
  const [wanted, setWanted] = useState(false);
  return (
    <NextLink
      {...props}
      prefetch={wanted}
      onMouseEnter={(event) => {
        setWanted(true);
        onMouseEnter?.(event);
      }}
      onTouchStart={(event) => {
        setWanted(true);
        onTouchStart?.(event);
      }}
      onFocus={(event) => {
        setWanted(true);
        onFocus?.(event);
      }}
    />
  );
}
