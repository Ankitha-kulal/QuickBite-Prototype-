import { useRef, useState, type FormEvent } from "react";

import { formatPaise, paiseToInput, parseRupees } from "../../money";
import type { Decision, ReviewDetail } from "../../reviewerApi";

interface Props {
  review: ReviewDetail;
  disabled: boolean;
  onDecide: (decision: Decision) => void;
}

export function DecisionForm({ review, disabled, onDecide }: Props) {
  // Integer paise throughout.
  const cap = review.eligibility.reduce((sum, item) => sum + item.max_refund_minor, 0);
  const proposed = review.proposed_amount_minor;
  const [amount, setAmount] = useState(proposed ? paiseToInput(proposed) : "");
  const [note, setNote] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<number | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const common = { note: note.trim(), expected_version: review.version };

  function approve(event: FormEvent) {
    event.preventDefault();
    const minor = parseRupees(amount);
    let wrong: string | null = null;
    if (minor === null) wrong = "Enter an amount in rupees, such as 99 or 99.50.";
    else if (minor <= 0) wrong = "The amount must be above ₹0.";
    else if (minor > cap) wrong = `The amount cannot be more than ${formatPaise(cap)}.`;
    setProblem(wrong);
    if (wrong) {
      input.current?.focus();
      return;
    }
    setConfirming(minor);
    dialog.current?.showModal();
  }

  function confirm() {
    dialog.current?.close();
    if (confirming !== null) {
      onDecide({ decision: "approve", amount_minor: confirming, ...common });
    }
  }

  return (
    <section aria-labelledby="decision-heading">
      <h3 id="decision-heading">Decision</h3>
      <form className="fields" onSubmit={approve} noValidate>
        <label htmlFor="amount">Refund amount (rupees)</label>
        <input
          id="amount"
          ref={input}
          inputMode="decimal"
          autoComplete="off"
          value={amount}
          disabled={cap <= 0}
          aria-invalid={problem !== null}
          aria-describedby="amount-help amount-problem"
          onChange={(event) => {
            setAmount(event.target.value);
            setProblem(null);
          }}
        />
        <p id="amount-help" className="hint">
          {cap > 0
            ? `At most ${formatPaise(cap)}.`
            : "The rules allow no refund, so this case cannot be approved."}
        </p>
        <p id="amount-problem" className="error" role="alert">
          {problem}
        </p>
        <label htmlFor="note">Note (optional)</label>
        <textarea id="note" rows={3} value={note} onChange={(e) => setNote(e.target.value)} />
        <div className="actions">
          <button type="submit" className="primary" disabled={disabled || cap <= 0}>
            Approve refund
          </button>
          <button
            type="button"
            className="secondary"
            disabled={disabled}
            onClick={() => onDecide({ decision: "request_evidence", ...common })}
          >
            Request evidence
          </button>
          <button
            type="button"
            className="secondary danger"
            disabled={disabled}
            onClick={() => onDecide({ decision: "reject", ...common })}
          >
            Reject
          </button>
        </div>
      </form>

      <dialog ref={dialog} className="confirm" aria-labelledby="confirm-heading">
        <h3 id="confirm-heading">Approve this refund?</h3>
        <p>
          {confirming !== null && formatPaise(confirming)} will be refunded for case{" "}
          {review.case_id}.
        </p>
        <div className="actions">
          {/* First, so it takes focus: Enter by habit does not pay. */}
          <button type="button" className="secondary" onClick={() => dialog.current?.close()}>
            Cancel
          </button>
          <button type="button" className="primary" onClick={confirm}>
            Confirm refund
          </button>
        </div>
      </dialog>
    </section>
  );
}
