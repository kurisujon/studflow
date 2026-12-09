"use client";

import {
  useEffect,
  useEffectEvent,
  useId,
  useRef,
  useState,
  type RefObject,
} from "react";
import { createPortal } from "react-dom";
import { FileText, RefreshCw, X } from "lucide-react";

import { AlertCircleIcon } from "@/components/home/icon-registry";
import { Button, buttonVariants } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { AIChatAPIError, getAICitationPassage } from "@/lib/api/ai-chat";
import type { AIChatCitation, AICitationPassage } from "@/types/ai-chat";

const FOCUSABLE_SELECTOR =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

const DEFAULT_STALE_NOTICE =
  "This document was re-indexed after this answer was generated, so the passage below may no longer match the current version.";

export type SourcePassageDrawerProps = {
  citation: AIChatCitation | null;
  initialPassage?: AICitationPassage | null;
  getToken: (options?: { skipCache?: boolean }) => Promise<string | null>;
  setCachedPassage: (citationId: string, passage: AICitationPassage) => void;
  triggerElementRef: RefObject<HTMLElement | null>;
  onClose: () => void;
};

type PassageLoadState = {
  retryNonce: number;
  passage: AICitationPassage | null;
  error: string | null;
  isNotFound: boolean;
};

function SourcePassageDrawerDialog({
  citation,
  initialPassage = null,
  getToken,
  setCachedPassage,
  triggerElementRef,
  onClose,
}: {
  citation: AIChatCitation;
  initialPassage?: AICitationPassage | null;
  getToken: (options?: { skipCache?: boolean }) => Promise<string | null>;
  setCachedPassage: (citationId: string, passage: AICitationPassage) => void;
  triggerElementRef: RefObject<HTMLElement | null>;
  onClose: () => void;
}) {
  const titleId = useId();
  const bodyId = useId();
  const drawerRef = useRef<HTMLDivElement | null>(null);
  const closeButtonRef = useRef<HTMLButtonElement | null>(null);
  const highlightRef = useRef<HTMLElement | null>(null);

  const [loadState, setLoadState] = useState<PassageLoadState | null>(null);
  const [retryNonce, setRetryNonce] = useState(0);

  const citationId = citation.id;

  const handleClose = useEffectEvent(() => {
    onClose();
  });

  const getAuthToken = useEffectEvent(() => getToken({ skipCache: true }));
  const cachePassage = useEffectEvent(
    (targetCitationId: string, loaded: AICitationPassage) => {
      setCachedPassage(targetCitationId, loaded);
    },
  );

  useEffect(() => {
    if (initialPassage) return;
    const controller = new AbortController();

    async function fetchPassage() {
      try {
        const token = await getAuthToken();
        if (controller.signal.aborted) return;
        if (!token) {
          throw new Error("Your session is unavailable. Please sign in again.");
        }
        const loaded = await getAICitationPassage(
          citationId,
          token,
          controller.signal,
        );
        if (controller.signal.aborted) return;
        cachePassage(citationId, loaded);
        setLoadState({
          retryNonce,
          passage: loaded,
          error: null,
          isNotFound: false,
        });
      } catch (loadError) {
        if (controller.signal.aborted) return;
        if (loadError instanceof Error && loadError.name === "AbortError") return;
        if (loadError instanceof AIChatAPIError && loadError.status === 404) {
          setLoadState({
            retryNonce,
            passage: null,
            error: "This cited passage is no longer available.",
            isNotFound: true,
          });
        } else {
          setLoadState({
            retryNonce,
            passage: null,
            error:
              loadError instanceof Error
                ? loadError.message
                : "Could not load the source passage.",
            isNotFound: false,
          });
        }
      }
    }

    void fetchPassage();
    return () => {
      controller.abort();
    };
  }, [citationId, initialPassage, retryNonce]);

  useEffect(() => {
    const previousOverflow = document.body.style.overflow;
    const fallbackFocus =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const triggerRef = triggerElementRef;
    document.body.style.overflow = "hidden";

    const getVisibleFocusable = () =>
      Array.from(
        drawerRef.current?.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR) ?? [],
      ).filter((element) => {
        if (element.closest("[hidden], [inert]")) return false;
        const style = window.getComputedStyle(element);
        return (
          style.display !== "none" &&
          style.visibility !== "hidden" &&
          element.getClientRects().length > 0
        );
      });

    const focusRaf = requestAnimationFrame(() => {
      closeButtonRef.current?.focus();
    });

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        handleClose();
        return;
      }
      if (event.key !== "Tab") return;

      const focusable = getVisibleFocusable();
      if (!focusable.length) {
        event.preventDefault();
        return;
      }
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      const activeElement = document.activeElement;
      const insideDrawer =
        activeElement instanceof Node && drawerRef.current?.contains(activeElement);

      if (!insideDrawer) {
        event.preventDefault();
        (event.shiftKey ? last : first).focus();
        return;
      }

      if (event.shiftKey && activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => {
      cancelAnimationFrame(focusRaf);
      window.removeEventListener("keydown", handleKeyDown);
      document.body.style.overflow = previousOverflow;
      requestAnimationFrame(() => {
        const target = triggerRef.current?.isConnected
          ? triggerRef.current
          : fallbackFocus?.isConnected
            ? fallbackFocus
            : null;
        target?.focus();
      });
    };
  }, [triggerElementRef]);

  const settled = loadState !== null && loadState.retryNonce === retryNonce;
  const loading = initialPassage === null && !settled;
  const passage = initialPassage ?? (settled ? loadState.passage : null);
  const error = initialPassage === null && settled ? loadState.error : null;
  const isNotFound = initialPassage === null && settled ? loadState.isNotFound : false;

  useEffect(() => {
    const mark = highlightRef.current;
    if (!mark) return;
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const raf = requestAnimationFrame(() => {
      mark.scrollIntoView({
        block: "center",
        behavior: reduced ? "auto" : "smooth",
      });
    });
    return () => cancelAnimationFrame(raf);
  }, [passage]);

  const displayTitle = passage?.title ?? citation.title;
  const codePoints = passage ? Array.from(passage.content) : [];
  const quoteStart = passage?.quote_start ?? null;
  const quoteEnd = passage?.quote_end ?? null;
  const hasValidQuote =
    passage !== null &&
    quoteStart !== null &&
    quoteEnd !== null &&
    Number.isInteger(quoteStart) &&
    Number.isInteger(quoteEnd) &&
    quoteStart >= 0 &&
    quoteStart < quoteEnd &&
    quoteEnd <= codePoints.length;

  const showStaleNotice = passage !== null && (passage.chunk_id === null || passage.stale);
  const staleNoticeText = passage?.note ?? DEFAULT_STALE_NOTICE;

  return (
    <div
      className="source-passage-drawer-backdrop"
      onClick={(event) => {
        if (event.target === event.currentTarget) {
          onClose();
        }
      }}
    >
      <div
        ref={drawerRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={bodyId}
        className="source-passage-drawer"
      >
        <header className="source-passage-drawer-header">
          <div className="source-passage-drawer-header-copy">
            <div className="source-passage-drawer-meta">
              <span className="source-passage-drawer-index-badge">
                [{citation.index}]
              </span>
              {passage && passage.page_number !== null ? (
                <span className="source-passage-drawer-pill">
                  Page {passage.page_number}
                </span>
              ) : null}
              {passage && passage.order_index !== null ? (
                <span className="source-passage-drawer-pill source-passage-drawer-pill-muted">
                  Passage #{passage.order_index + 1}
                </span>
              ) : null}
            </div>
            <div className="source-passage-drawer-title-row">
              <span className="source-passage-drawer-title-icon" aria-hidden="true">
                <FileText size={16} />
              </span>
              <h2 id={titleId} className="source-passage-drawer-title">
                {displayTitle}
              </h2>
            </div>
          </div>
          <button
            ref={closeButtonRef}
            type="button"
            className={buttonVariants({
              variant: "ghost",
              size: "icon-sm",
              className: "source-passage-drawer-close",
            })}
            aria-label="Close source passage"
            onClick={onClose}
          >
            <X size={16} />
          </button>
        </header>

        <div id={bodyId} className="source-passage-drawer-body">
          {loading ? (
            <div
              className="source-passage-drawer-skeleton"
              role="status"
              aria-label="Loading source passage"
            >
              <Skeleton className="h-4 w-3/4" />
              <Skeleton className="h-4 w-full" />
              <Skeleton className="h-4 w-11/12" />
              <Skeleton className="h-4 w-5/6" />
              <Skeleton className="h-4 w-full" />
              <Skeleton className="h-4 w-2/3" />
              <span className="sr-only">Loading source passage…</span>
            </div>
          ) : error ? (
            <div className="source-passage-drawer-error" role="alert">
              <AlertCircleIcon size={18} className="shrink-0 mt-0.5" aria-hidden="true" />
              <div className="source-passage-drawer-error-copy">
                <p className="source-passage-drawer-error-title">
                  {isNotFound ? "Passage not found" : "Could not load passage"}
                </p>
                <p className="source-passage-drawer-error-detail">{error}</p>
                <div className="source-passage-drawer-error-actions">
                  {!isNotFound ? (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() => setRetryNonce((count) => count + 1)}
                    >
                      <RefreshCw size={14} />
                      Retry
                    </Button>
                  ) : null}
                  <Button type="button" variant="ghost" size="sm" onClick={onClose}>
                    Close
                  </Button>
                </div>
              </div>
            </div>
          ) : passage ? (
            <div className="source-passage-drawer-content">
              {showStaleNotice ? (
                <div className="source-passage-drawer-notice" role="status">
                  <AlertCircleIcon size={16} className="shrink-0 mt-0.5" aria-hidden="true" />
                  <span>{staleNoticeText}</span>
                </div>
              ) : null}

              {!hasValidQuote && passage.chunk_id !== null && !passage.note ? (
                <p className="source-passage-drawer-helper">
                  Showing the cited excerpt without an inline highlight.
                </p>
              ) : null}

              <div className="source-passage-text">
                {passage.has_more_before ? (
                  <span className="source-passage-ellipsis" aria-hidden="true">
                    …{" "}
                  </span>
                ) : null}
                {hasValidQuote ? (
                  <>
                    {codePoints.slice(0, quoteStart).join("")}
                    <mark ref={highlightRef} className="source-passage-highlight">
                      {codePoints.slice(quoteStart, quoteEnd).join("")}
                    </mark>
                    {codePoints.slice(quoteEnd).join("")}
                  </>
                ) : (
                  passage.content
                )}
                {passage.has_more_after ? (
                  <span className="source-passage-ellipsis" aria-hidden="true">
                    {" "}
                    …
                  </span>
                ) : null}
              </div>
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
}

export function SourcePassageDrawer({
  citation,
  initialPassage = null,
  getToken,
  setCachedPassage,
  triggerElementRef,
  onClose,
}: SourcePassageDrawerProps) {
  if (!citation || typeof document === "undefined") {
    return null;
  }

  return createPortal(
    <SourcePassageDrawerDialog
      key={citation.id}
      citation={citation}
      initialPassage={initialPassage}
      getToken={getToken}
      setCachedPassage={setCachedPassage}
      triggerElementRef={triggerElementRef}
      onClose={onClose}
    />,
    document.body,
  );
}
