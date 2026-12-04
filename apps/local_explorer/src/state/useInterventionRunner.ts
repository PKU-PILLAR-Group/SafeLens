import { useCallback, useEffect, useRef, useState } from "react";
import { JobProgressStream } from "./jobProgressStream";

import {
  cancelInterventionJob,
  interventionJobSchema,
  promptJobEventsUrl,
  submitInterventionJob,
  type InterventionJob,
  type InterventionRunInput
} from "../api/explorerClient";
import type { ExplorerRun } from "../types";
import {
  jobComputationFailure,
  jobFailureFromError,
  jobProtocolFailure,
  jobStreamFailure,
  type JobFailure
} from "../jobFailure";

export function useInterventionRunner(
  onRunReady: (run: ExplorerRun, job: InterventionJob) => void
) {
  const [job, setJob] = useState<InterventionJob | null>(null);
  const [error, setError] = useState<JobFailure | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const submissionRef = useRef<AbortController | null>(null);
  const streamRef = useRef<JobProgressStream | null>(null);
  const activeRef = useRef<{ id: string; generation: number } | null>(null);
  const cancelRequestedRef = useRef(false);
  const generationRef = useRef(0);
  const deliveredRef = useRef(new Set<string>());

  const closeStream = useCallback(() => {
    submissionRef.current?.abort();
    streamRef.current?.close();
    streamRef.current = null;
  }, []);

  const applySnapshot = useCallback((snapshot: InterventionJob, generation: number) => {
    if (activeRef.current?.id !== snapshot.id || activeRef.current.generation !== generation) return;
    setJob(snapshot);
    setError(snapshot.status === "error"
      ? jobComputationFailure(snapshot.kind, snapshot.error ?? snapshot.detail)
      : null);
    if (snapshot.status === "ready" && snapshot.result && !deliveredRef.current.has(snapshot.id)) {
      deliveredRef.current.add(snapshot.id);
      closeStream();
      onRunReady(snapshot.result as ExplorerRun, snapshot);
    } else if (snapshot.status === "error" || snapshot.status === "cancelled") {
      closeStream();
    }
  }, [closeStream, onRunReady]);

  const submit = useCallback(async (input: InterventionRunInput) => {
    closeStream();
    const generation = ++generationRef.current;
    const controller = new AbortController();
    submissionRef.current = controller;
    cancelRequestedRef.current = false;
    activeRef.current = { id: "submitting", generation };
    setJob(null);
    setError(null);
    setSubmitting(true);
    await new Promise<void>((resolve) => setTimeout(resolve, 0));
    try {
      const submitted = await submitInterventionJob(input, controller.signal);
      if (activeRef.current?.generation !== generation) return;
      activeRef.current = { id: submitted.id, generation };
      setJob(submitted);
      setSubmitting(false);
      if (cancelRequestedRef.current) {
        cancelRequestedRef.current = false;
        try {
          applySnapshot(await cancelInterventionJob(submitted.id), generation);
        } catch (caught) {
          setError(jobFailureFromError(caught, "cancellation", "Intervention cancellation failed."));
        }
        return;
      }
      const stream = new JobProgressStream(promptJobEventsUrl(submitted.id));
      streamRef.current = stream;
      stream.addEventListener("job", (event) => {
        if (!(event instanceof MessageEvent)) return;
        let input: unknown;
        try {
          input = JSON.parse(event.data);
        } catch {
          closeStream();
          setError(jobProtocolFailure(
            "Intervention progress stream returned invalid JSON.",
            "intervention_stream_invalid_json"
          ));
          return;
        }
        const parsed = interventionJobSchema.safeParse(input);
        if (!parsed.success) {
          closeStream();
          const issue = parsed.error.issues[0];
          const location = issue?.path.length ? ` (${issue.path.join(".")})` : "";
          setError(jobProtocolFailure(
            `Intervention progress payload failed validation${location}: ${issue?.message ?? "unknown schema error"}.`,
            "intervention_stream_invalid_schema"
          ));
          return;
        }
        applySnapshot(parsed.data, generation);
      });
      stream.onerror = () => {
        if (activeRef.current?.generation !== generation) return;
        closeStream();
        setError((current) => current ?? jobStreamFailure(
          "Task status is unavailable. Check the backend before submitting another job."
        ));
      };
    } catch (caught) {
      if (activeRef.current?.generation !== generation) return;
      activeRef.current = null;
      setSubmitting(false);
      setError(jobFailureFromError(caught, "submission", "Intervention submission failed."));
    }
  }, [applySnapshot, closeStream]);

  const cancel = useCallback(async () => {
    const active = activeRef.current;
    if (!active) return;
    if (active.id === "submitting") {
      cancelRequestedRef.current = true;
      submissionRef.current?.abort();
      return;
    }
    try {
      applySnapshot(await cancelInterventionJob(active.id), active.generation);
    } catch (caught) {
      setError(jobFailureFromError(caught, "cancellation", "Intervention cancellation failed."));
    }
  }, [applySnapshot]);

  const reset = useCallback(() => {
    closeStream();
    generationRef.current += 1;
    cancelRequestedRef.current = false;
    activeRef.current = null;
    setSubmitting(false);
    setJob(null);
    setError(null);
  }, [closeStream]);

  useEffect(() => () => {
    const active = activeRef.current;
    closeStream();
    if (active && active.id !== "submitting") void cancelInterventionJob(active.id).catch(() => undefined);
  }, [closeStream]);

  return { job, error, submit, cancel, reset, submitting };
}
