"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { clearToken, getRole, getToken } from "../lib/auth";
import Logo from "./components/Logo";

export default function NavBar() {
  const [signedIn, setSignedIn] = useState(false);
  const [isAdmin, setIsAdmin] = useState(false);
  const [open, setOpen] = useState(false);
  // NavBar lives in the root layout, so client-side navigation does not remount it.
  // Re-checking on every pathname change keeps it in sync after login/register/sign-out.
  const pathname = usePathname();

  useEffect(() => {
    setSignedIn(Boolean(getToken()));
    setIsAdmin(getRole() === "admin");
    setOpen(false);
  }, [pathname]);

  function signOut() {
    clearToken();
    window.location.href = "/login";
  }

  const link = (href, label) => (
    <Link
      href={href}
      className={pathname === href || (href !== "/" && pathname.startsWith(href + "/")) ? "active" : ""}
    >
      {label}
    </Link>
  );

  return (
    <header className="topbar">
      <div className="topbar-inner">
        <Link href="/" className="brand" aria-label="KLE Technological University student document portal, home">
          <Logo />
          <span className="brand-sub">{isAdmin ? "Administration" : "Student document portal"}</span>
        </Link>

        <button
          type="button"
          className="nav-toggle"
          aria-label="Toggle navigation menu"
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
        >
          <span /><span /><span />
        </button>

        <nav className={`nav-links ${open ? "open" : ""}`} aria-label="Main">
          {link("/", "Home")}
          {signedIn ? (
            <>
              {isAdmin ? (
                link("/admin", "Admin dashboard")
              ) : (
                <>
                  {link("/dashboard", "Dashboard")}
                  {link("/apply", "New application")}
                  {link("/account/security", "Account security")}
                </>
              )}
              <button type="button" className="btn btn-secondary btn-sm" onClick={signOut}>
                Sign out
              </button>
            </>
          ) : (
            <>
              {link("/login", "Sign in")}
              <Link href="/register" className="btn btn-sm">Register</Link>
            </>
          )}
        </nav>
      </div>
    </header>
  );
}
