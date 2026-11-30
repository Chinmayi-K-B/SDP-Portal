"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { apiGet } from "../lib/api";
import { getToken } from "../lib/auth";
import { documentTypeInfo } from "../lib/status";

const STEPS = [
  ["Submit your application", "Choose the document you need and upload your supporting documents."],
  ["Documents are read automatically", "Text and key details are extracted from your uploads — no extra clicks."],
  ["Eligibility is checked", "The application is checked against the rules for the document you requested."],
  ["Pay and track progress", "Pay the fee (sandbox in this prototype) and follow every status change on a timeline."],
];

export default function HomePage() {
  const [signedIn, setSignedIn] = useState(false);
  const [types, setTypes] = useState({ state: "loading", items: [] });

  useEffect(() => {
    setSignedIn(Boolean(getToken()));
    apiGet("/api/document-types")
      .then((items) => setTypes({ state: "ok", items }))
      .catch(() => setTypes({ state: "error", items: [] }));
  }, []);

  return (
    <>
      <section className="hero">
        <div className="hero-inner">
          <h1>Request your academic documents online</h1>
          <p className="lead">
            Apply for transcripts, certificates and grade cards in one place, then follow your
            application from submission to completion.
          </p>
          <div className="btn-row">
            {signedIn ? (
              <>
                <Link href="/apply" className="btn btn-on-red btn-lg">Start a new application</Link>
                <Link href="/dashboard" className="btn btn-outline-on-red btn-lg">Go to dashboard</Link>
              </>
            ) : (
              <>
                <Link href="/register" className="btn btn-on-red btn-lg">Register to apply</Link>
                <Link href="/login" className="btn btn-outline-on-red btn-lg">Sign in</Link>
              </>
            )}
          </div>
        </div>
      </section>

      <main className="container">
        <section className="section">
          <h2>Documents you can request</h2>
          <p className="muted">Choose one when you start an application.</p>
          {types.state === "loading" && (
            <div className="grid grid-4">
              {[0, 1, 2, 3].map((i) => <div key={i} className="skeleton" />)}
            </div>
          )}
          {types.state === "error" && (
            <p className="muted">
              The list of documents could not be loaded right now. You can still{" "}
              <Link href={signedIn ? "/apply" : "/login"}>{signedIn ? "start an application" : "sign in"}</Link>.
            </p>
          )}
          {types.state === "ok" && (
            <div className="grid grid-4">
              {types.items.map((t) => (
                <div key={t.id} className="tile">
                  <h3>{t.name}</h3>
                  <p>{documentTypeInfo(t.code)}</p>
                </div>
              ))}
            </div>
          )}
        </section>

        <section className="section">
          <h2>How it works</h2>
          <p className="muted">Four steps, from application to payment.</p>
          <div className="grid grid-4">
            {STEPS.map(([title, text], i) => (
              <div key={title} className="tile">
                <span className="step-no">{i + 1}</span>
                <h3>{title}</h3>
                <p>{text}</p>
              </div>
            ))}
          </div>
        </section>
      </main>
    </>
  );
}
