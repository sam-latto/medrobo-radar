"use client";

import { useState } from "react";
import { api, ApiError, type BriefFeedback } from "@/lib/api";
import { Button } from "@/components/ui/button";

const MAX_COMMENT = 500;

/** "Was this brief useful?" under each brief (PRD 11.2). One answer per user per brief;
 *  answering again changes it. "No" offers an optional short comment. */
export function BriefFeedbackPrompt({ briefId, initial }: { briefId: string; initial: BriefFeedback | null }) {
  const [answer, setAnswer] = useState<BriefFeedback | null>(initial);
  const [comment, setComment] = useState(initial?.comment ?? "");
  const [commentOpen, setCommentOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save(useful: boolean, text: string | null) {
    const previous = answer;
    setAnswer({ useful, comment: useful ? null : text });  // show the choice right away
    setSaving(true);
    setError(null);
    try {
      const saved = await api<BriefFeedback>(`/briefs/${briefId}/feedback`, {
        method: "PUT",
        body: { useful, comment: text },
      });
      setAnswer(saved);
      return true;
    } catch (e) {
      setAnswer(previous);
      setError(e instanceof ApiError ? e.message : "We couldn't save your answer. Please try again.");
      return false;
    } finally {
      setSaving(false);
    }
  }

  async function choose(useful: boolean) {
    if (useful) {
      setCommentOpen(false);
      await save(true, null);
    } else {
      if (await save(false, answer?.useful === false ? answer.comment : null)) setCommentOpen(true);
    }
  }

  async function sendComment(e: React.FormEvent) {
    e.preventDefault();
    if (await save(false, comment.trim() || null)) setCommentOpen(false);
  }

  return (
    <section
      aria-labelledby="feedback-heading"
      className="mt-2 flex flex-col gap-3 rounded-md border border-border bg-surface-subtle px-4 py-3.5 font-sans print:hidden"
    >
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <h2 id="feedback-heading" className="text-body font-medium text-ink">
          Was this brief useful?
        </h2>
        <div role="group" aria-labelledby="feedback-heading" className="flex gap-2">
          <Button variant="pill" aria-pressed={answer?.useful === true} disabled={saving} onClick={() => choose(true)}>
            Yes
          </Button>
          <Button variant="pill" aria-pressed={answer?.useful === false} disabled={saving} onClick={() => choose(false)}>
            No
          </Button>
        </div>
        {answer && !commentOpen && (
          <p className="text-small text-muted" role="status">
            Thanks for the feedback.
            {answer.useful === false && (
              <>
                {" "}
                <Button variant="text" size="inline" className="text-small" onClick={() => setCommentOpen(true)}>
                  {answer.comment ? "Edit your comment" : "Add a comment"}
                </Button>
              </>
            )}
          </p>
        )}
      </div>

      {commentOpen && answer?.useful === false && (
        <form onSubmit={sendComment} className="flex flex-col gap-2">
          <label htmlFor="feedback-comment" className="text-small text-ink-3">
            What would have made it more useful? (optional)
          </label>
          <textarea
            id="feedback-comment"
            value={comment}
            maxLength={MAX_COMMENT}
            rows={2}
            onChange={(e) => setComment(e.target.value)}
            className="w-full rounded-base border border-border-input bg-white px-2.5 py-2 text-body text-ink placeholder:text-placeholder"
            placeholder="For example: more on deal sizes, shorter, a company I follow was missing"
          />
          <div className="flex items-center gap-3">
            <Button type="submit" disabled={saving}>
              Send
            </Button>
            <Button variant="text" onClick={() => setCommentOpen(false)} disabled={saving}>
              Skip
            </Button>
            <span className="ml-auto text-small text-muted">
              {comment.length}/{MAX_COMMENT}
            </span>
          </div>
        </form>
      )}

      {error && (
        <p role="alert" className="rounded-base bg-danger-tint px-3 py-2 text-small text-danger">
          {error}
        </p>
      )}
    </section>
  );
}
