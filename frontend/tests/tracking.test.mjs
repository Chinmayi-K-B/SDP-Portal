import test from "node:test";
import assert from "node:assert/strict";
import { addressMatchesDestination, isSafeTrackingUrl, nextStatuses, needsConsignment, validateAddress } from "../lib/tracking.js";

const india = { recipient_name: "Anita Rao", line1: "12 MG Road", city: "Hubballi", state: "Karnataka", postal_code: "580031", country: "India", contact_number: "+91 98765 43210" };
const uk = { recipient_name: "Anita Rao", line1: "221B Baker Street", city: "London", state: "", postal_code: "NW1 6XE", country: "United Kingdom", contact_number: "+44 20 7946 0958" };

test("Indian and international addresses follow different rules", () => {
  assert.equal(validateAddress(india), "");
  assert.equal(validateAddress(uk), "");
  assert.match(validateAddress({ ...india, postal_code: "58003" }), /PIN code must be 6 digits/);
  assert.match(validateAddress({ ...india, contact_number: "12345" }), /Indian mobile/);
  assert.equal(validateAddress({ ...uk, country: "Ireland", postal_code: "" }), ""); // some countries have no postal code
  assert.match(validateAddress({ ...uk, contact_number: "abc" }), /valid phone number/);
  assert.match(validateAddress({ ...india, state: "" }), /State is required/);
});

test("the address country must agree with the delivery destination", () => {
  assert.match(addressMatchesDestination(uk, "India"), /must be India/);
  assert.match(addressMatchesDestination(india, "Abroad"), /in India/);
  assert.equal(addressMatchesDestination(india, "India"), "");
  assert.equal(addressMatchesDestination(uk, "Abroad"), "");
});

test("only public https tracking links are links", () => {
  for (const ok of ["https://www.indiapost.gov.in/track?id=1", "https://track.aftership.com/x"]) assert.equal(isSafeTrackingUrl(ok), true, ok);
  for (const bad of ["javascript:alert(1)", "http://courier.example/t", "https://127.0.0.1/t", "https://localhost/t", "https://u:p@courier.example/t", "https://courier/t", "", null, "https://a.example/x y"])
    assert.equal(isSafeTrackingUrl(bad), false, String(bad));
});

test("status choices follow the allowed transitions; delivered is final", () => {
  assert.deepEqual(nextStatuses("DELIVERED"), ["DELIVERED"]);
  assert.ok(nextStatuses("DISPATCHED").includes("IN_TRANSIT") && !nextStatuses("DISPATCHED").includes("READY_FOR_DISPATCH"));
  assert.equal(needsConsignment("READY_FOR_DISPATCH"), false);
  assert.equal(needsConsignment("DISPATCHED"), true);
});
