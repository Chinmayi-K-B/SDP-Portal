import { formatRupees } from "../../lib/status";

// The itemised price (document charge, postal charge, total). The numbers come from the backend (pricing snapshot / fee
// preview); nothing is calculated here. `pricing` may be null for older applications that only have a single stored fee.
export default function PriceBreakdown({ pricing, total, label = "Fee" }) {
  const items = pricing?.items?.length ? pricing.items : [{ code: "total", label, quantity: 1, unit_amount: total, amount: total }];
  return (
    <table className="price-breakdown" aria-label="Fee breakdown">
      <thead>
        <tr><th scope="col">Item</th><th scope="col" className="num">Qty</th><th scope="col" className="num">Rate</th><th scope="col" className="num">Amount</th></tr>
      </thead>
      <tbody>
        {items.map((i, n) => (
          <tr key={`${i.code}-${n}`}>
            <td>{i.label}</td><td className="num">{i.quantity}</td>
            <td className="num">{formatRupees(i.unit_amount)}</td><td className="num">{formatRupees(i.amount)}</td>
          </tr>
        ))}
      </tbody>
      <tfoot>
        <tr><th scope="row" colSpan={3}>Total</th><td className="num total">{formatRupees(total ?? pricing?.total)}</td></tr>
      </tfoot>
    </table>
  );
}
