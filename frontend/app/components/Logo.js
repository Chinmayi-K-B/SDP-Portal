"use client";

import { useEffect, useRef, useState } from "react";

// The official KLE Technological University logo is served from frontend/public/kle-logo.png.
// Until that file is added the portal shows a plain "KLE" mark with the university name instead, so
// nothing breaks and no logo is ever invented. To change the file name, change this one constant.
export const LOGO_SRC = "/kle-logo.png";

export default function Logo({ size = "md", showName = true }) {
  const ref = useRef(null);
  const [missing, setMissing] = useState(false);

  // An <img> that fails before React hydrates never fires onError, so check it once on mount as well.
  useEffect(() => {
    const img = ref.current;
    if (img && img.complete && img.naturalWidth === 0) setMissing(true);
  }, []);

  return (
    <span className={`logo ${size === "lg" ? "logo-lg" : ""}`}>
      {missing ? (
        <>
          <span className="logo-mark" aria-hidden="true">KLE</span>
          {showName && <span className="logo-name">KLE Technological University</span>}
        </>
      ) : (
        // eslint-disable-next-line @next/next/no-img-element
        <img ref={ref} className="logo-img" src={LOGO_SRC} alt="KLE Technological University"
          onError={() => setMissing(true)} />
      )}
    </span>
  );
}
