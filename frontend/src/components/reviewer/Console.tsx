import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError } from "../../api";
import { formatPaise } from "../../money";
import {
  decide,
  getReview,
  listReviews,
  type Decision,
  type Review,
  type ReviewDetail,
} from "../../reviewerApi";
import { AppHeader } from "../AppHeader";
import { LogoutIcon } from "../icons";
import { Timestamp } from "../Timestamp";
import { CaseDetail } from "./CaseDetail";

const DONE: Record<Decision["decision"], string> = {
  approve: "Approval accepted. The refund is being processed.",
  reject: "Rejection accepted.",
  request_evidence: "Request for more evidence accepted.",
};

interface Props {
  token: string;
  onLogout: (notice: string | null) => void;
}

export function Console({ token, onLogout }: Props) {
  const [reviews, setReviews] = useState<Review[] | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<ReviewDetail | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  /** Bumped to read the queue and the open case again. */
  const [reload, setReload] = useState(0);
  /** Decided in this tab, in case the queue has not caught up. */
  const decided = useRef(new Set<string>());
  const items = useRef(new Map<string, HTMLButtonElement>());

  const unauthorized = useCallback(
    () => onLogout("Your session expired. Log in again."),
    [onLogout],
  );

  /** True when the error ended the session. */
  const sessionEnded = useCallback(
    (failure: ApiError) => {
      if (failure.status === 401) unauthorized();
      else if (failure.status === 403) onLogout("This login does not have the reviewer role.");
      else return false;
      return true;
    },
    [unauthorized, onLogout],
  );

  const problem = (cause: unknown) =>
    cause instanceof ApiError ? cause : new ApiError(0, "Something went wrong.");

  useEffect(() => {
    let stopped = false;
    listReviews(token)
      .then((all) => {
        if (stopped) return;
        const open = all.filter((r) => !decided.current.has(`${r.investigation_id}:${r.version}`));
        setReviews(open);
        setSelected((id) => (open.some((r) => r.investigation_id === id) ? id : null));
      })
      .catch((cause) => {
        if (stopped) return;
        const failure = problem(cause);
        if (!sessionEnded(failure)) setError(`Could not load the queue. ${failure.message}`);
      });
    return () => {
      stopped = true;
    };
  }, [token, reload, sessionEnded]);

  useEffect(() => {
    setDetail(null);
    if (!selected) return;
    let stopped = false;
    getReview(token, selected)
      .then((review) => !stopped && setDetail(review))
      .catch((cause) => {
        if (stopped) return;
        const failure = problem(cause);
        if (sessionEnded(failure)) return;
        if (failure.status === 404) {
          setSelected(null);
          setError((shown) => shown ?? "That case is no longer waiting for review.");
          setReload((n) => n + 1);
        } else setError(`Could not load the case. ${failure.message}`);
      });
    return () => {
      stopped = true;
    };
  }, [token, selected, reload, sessionEnded]);

  function refresh() {
    setError(null);
    setMessage(null);
    setReload((n) => n + 1);
  }

  function open(id: string) {
    setError(null);
    setMessage(null);
    setSelected(id);
  }

  function back() {
    const id = selected;
    setSelected(null);
    // The list is hidden on a narrow screen until this render.
    requestAnimationFrame(() => id && items.current.get(id)?.focus());
  }

  async function onDecide(decision: Decision) {
    if (!detail || busy) return;
    const { investigation_id: id, version } = detail;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await decide(token, id, decision);
      decided.current.add(`${id}:${version}`);
      setMessage(DONE[decision.decision]);
      setSelected(null);
      setReload((n) => n + 1);
    } catch (cause) {
      const failure = problem(cause);
      if (sessionEnded(failure)) return;
      if (failure.status === 409) {
        setError(
          "This case changed or was already decided. Your decision was not recorded. " +
            "Check the latest details before deciding again.",
        );
        setReload((n) => n + 1);
      } else if (failure.status === 422) {
        setError(`Your decision was not accepted: ${failure.message}`);
      } else if (failure.status === 404) {
        setError("That case is no longer waiting for review.");
        setSelected(null);
        setReload((n) => n + 1);
      } else if (failure.status === 429) {
        setError(`Too many requests. Try again in ${failure.retryAfter} s.`);
      } else {
        setError(
          `No confirmation. ${failure.message} The decision may or may not be recorded; ` +
            "refresh before trying again.",
        );
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className={`console ${selected ? "has-selection" : ""}`}>
      <AppHeader title="Reviewer console" subtitle="QuickBite">
        <button
          type="button"
          className="icon-button"
          aria-label="Log out"
          title="Log out"
          onClick={() => onLogout(null)}
        >
          <LogoutIcon />
        </button>
      </AppHeader>

      <p className="banner success" role="status">
        {message}
      </p>
      <p className="banner error" role="alert">
        {error}
      </p>

      <div className="panes">
        <section className="queue" aria-labelledby="queue-heading">
          <div className="queue-head">
            <h2 id="queue-heading">Waiting for review</h2>
            <button type="button" className="secondary" onClick={refresh}>
              Refresh
            </button>
          </div>
          {reviews === null && <p>Loading...</p>}
          {reviews?.length === 0 && <p>Nothing is waiting for review.</p>}
          <ul>
            {reviews?.map((review) => (
              <li key={review.investigation_id}>
                <button
                  type="button"
                  ref={(node) => {
                    if (node) items.current.set(review.investigation_id, node);
                  }}
                  aria-current={selected === review.investigation_id}
                  onClick={() => open(review.investigation_id)}
                >
                  <span className="row">
                    <strong>Case {review.case_id}</strong>
                    {review.priority === "high" && (
                      <span className="chip chip-high">High priority</span>
                    )}
                  </span>
                  <span className="row">
                    <span>
                      {review.proposed_amount_minor === null
                        ? "No amount proposed"
                        : `Proposed ${formatPaise(review.proposed_amount_minor)}`}
                    </span>
                    <Timestamp value={review.created_at} />
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </section>

        <div className="detail">
          {!selected && <p className="hint">Select a case to review it.</p>}
          {selected && (
            <button type="button" className="secondary back" onClick={back}>
              Back to queue
            </button>
          )}
          {selected && !detail && <p>Loading case...</p>}
          {detail && detail.investigation_id === selected && (
            <CaseDetail
              key={`${detail.investigation_id}:${detail.version}`}
              review={detail}
              token={token}
              busy={busy}
              onDecide={onDecide}
              onUnauthorized={unauthorized}
            />
          )}
        </div>
      </div>
    </main>
  );
}
