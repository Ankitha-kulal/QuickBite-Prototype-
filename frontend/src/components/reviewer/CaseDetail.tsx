import { useEffect, useRef } from "react";

import { formatPaise } from "../../money";
import type { Decision, ReviewDetail } from "../../reviewerApi";
import { SentPhoto } from "../SentPhoto";
import { Timestamp } from "../Timestamp";
import { DecisionForm } from "./DecisionForm";

const words = (value: string) => value.replaceAll("_", " ");

interface Props {
  review: ReviewDetail;
  token: string;
  busy: boolean;
  onDecide: (decision: Decision) => void;
  onUnauthorized: () => void;
}

export function CaseDetail({ review, token, busy, onDecide, onUnauthorized }: Props) {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => heading.current?.focus(), []);
  const { order } = review;

  return (
    <>
      <h2 ref={heading} tabIndex={-1}>
        Case {review.case_id}
      </h2>
      <p className="badges">
        {review.priority === "high" && <span className="chip chip-high">High priority</span>}
        <span className="chip">
          {review.ownership === "verified" ? "Ownership verified" : "Receipt only"}
        </span>
      </p>

      <section aria-labelledby="risk-heading">
        <h3 id="risk-heading">Risk reasons</h3>
        {review.risk_reasons.length === 0 ? (
          <p>None recorded.</p>
        ) : (
          <ul>
            {review.risk_reasons.map((reason, i) => (
              <li key={i}>{words(reason)}</li>
            ))}
          </ul>
        )}
      </section>

      <section aria-labelledby="order-heading">
        <h3 id="order-heading">Order {order.order_id}</h3>
        <p className="hint">
          {words(order.channel)} order, placed <Timestamp value={order.placed_at} />
        </p>
        <table>
          <thead>
            <tr>
              <th scope="col">Item</th>
              <th scope="col">Qty</th>
              <th scope="col">Unit price</th>
            </tr>
          </thead>
          <tbody>
            {order.items.map((item, i) => (
              <tr key={i}>
                <td>{item.name}</td>
                <td>{item.quantity}</td>
                <td>{formatPaise(item.unit_price_minor)}</td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr>
              <th scope="row" colSpan={2}>
                Total
              </th>
              <td>{formatPaise(order.total_minor)}</td>
            </tr>
          </tfoot>
        </table>
      </section>

      <section aria-labelledby="issues-heading">
        <h3 id="issues-heading">Reported issues</h3>
        <ul>
          {review.issues.map((issue, i) => (
            <li key={i}>
              {issue.item_name}: {words(issue.issue_type)}, quantity {issue.claimed_qty}
              {issue.customer_note && <p className="quote">{issue.customer_note}</p>}
            </li>
          ))}
        </ul>
      </section>

      <section aria-labelledby="checks-heading">
        <h3 id="checks-heading">Rule checks</h3>
        {review.eligibility.map((item, i) => (
          <div className="check" key={i}>
            <h4>{item.item_name}</h4>
            <ul>
              {item.checks.map((check, j) => (
                <li key={j}>
                  <strong className={check.passed ? "passed" : "failed"}>
                    {check.passed ? "Passed" : "Failed"}
                  </strong>{" "}
                  {words(check.name)}
                </li>
              ))}
            </ul>
            <p className="hint">
              Up to {formatPaise(item.max_refund_minor)}, clause {item.clause_id}
            </p>
          </div>
        ))}
      </section>

      <section aria-labelledby="evidence-heading">
        <h3 id="evidence-heading">Evidence</h3>
        {review.evidence.length === 0 && <p>No photos.</p>}
        {review.evidence.map((photo, i) => (
          <div className="evidence" key={photo.attachment_id}>
            <SentPhoto
              token={token}
              base="/internal/ai"
              alt={`Evidence photo ${i + 1}`}
              attachmentId={photo.attachment_id}
              number={i + 1}
              onUnauthorized={onUnauthorized}
            />
            <div>
              <h4>{words(photo.kind)}</h4>
              <ul>
                {photo.observations.map((observation, j) => (
                  <li key={j}>{observation}</li>
                ))}
              </ul>
            </div>
          </div>
        ))}
      </section>

      {review.citations.length > 0 && (
        <section aria-labelledby="sources-heading">
          <h3 id="sources-heading">Policy sources</h3>
          <ul>
            {review.citations.map((citation, i) => (
              <li key={i}>
                {citation.title} ({citation.clause_id})
              </li>
            ))}
          </ul>
        </section>
      )}

      <DecisionForm review={review} disabled={busy} onDecide={onDecide} />
    </>
  );
}
