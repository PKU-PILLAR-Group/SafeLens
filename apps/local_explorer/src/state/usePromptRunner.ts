import { useCallback, useEffect, useRef, useState } from "react";
import { JobProgressStream } from "./jobProgressStream";

import {
  cancelPromptJob,
  ExplorerApiError,
  fetchPromptJob,
  promptJobEventsUrl,
  promptJobSchema,
  submitPromptJob,
  type PromptJob,
  type PromptRunInput
} from "../api/explorerClient";
import type { ExplorerRun } from "../types";
import {
  jobComputationFailure,
  jobFailureFromError,
  jobProtocolFailure,
  jobStreamFailure,
  type JobFailure
} from "../jobFailure";

interface PromptRunnerState {
  job: PromptJob | null;
  error: JobFailure | null;
}

export function usePromptRunner(onRunReady: (run: ExplorerRun, job: PromptJob) => void) {
  const [state, setState] = useState<PromptRunnerState>({ job: null, error: null });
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

  const applySnapshot = useCallback((snapshot: PromptJob, generation: number) => {
    if (activeRef.current?.id !== snapshot.id || activeRef.current.generation !== generation) return;
    setState({
      job: snapshot,
      error: snapshot.status === "error"
        ? jobComputationFailure(snapshot.kind, snapshot.error ?? snapshot.detail)
        : null
    });
    if (snapshot.status === "ready" && snapshot.result && !deliveredRef.current.has(snapshot.id)) {
      deliveredRef.current.add(snapshot.id);
      closeStream();
      onRunReady(snapshot.result as ExplorerRun, snapshot);
    } else if (snapshot.status === "error" || snapshot.status === "cancelled") {
      closeStream();
    }
  }, [closeStream, onRunReady]);

  const connect = useCallback((jobId: string, generation: number) => {
    const stream = new JobProgressStream(promptJobEventsUrl(jobId));
    streamRef.current = stream;
    stream.addEventListener("job", (event) => {
      if (!(event instanceof MessageEvent)) return;
      let input: unknown;
      try {
        input = JSON.parse(event.data);
      } catch {
        closeStream();
        setState((current) => ({
          ...current,
          error: jobProtocolFailure(
            "Prompt progress stream returned invalid JSON.",
            "prompt_stream_invalid_json"
          )
        }));
        return;
      }
      const parsed = promptJobSchema.safeParse(input);
      if (!parsed.success) {
        closeStream();
        setState((current) => ({
          ...current,
          error: jobProtocolFailure(
            "Prompt progress payload failed validation.",
            "prompt_stream_invalid_schema"
          )
        }));
        return;
      }
      applySnapshot(parsed.data, generation);
    });
    stream.onerror = () => {
      if (activeRef.current?.generation !== generation) return;
      closeStream();
      setState((current) => ({
        ...current,
        error: current.job?.status === "ready" || current.job?.status === "cancelled"
          ? current.error
          : current.error ?? jobStreamFailure("Prompt progress stream disconnected. Retry the job.")
      }));
    };
  }, [applySnapshot, closeStream]);

  const submit = useCallback(async (input: PromptRunInput) => {
    closeStream();
    const generation = ++generationRef.current;
    const controller = new AbortController();
    submissionRef.current = controller;
    cancelRequestedRef.current = false;
    activeRef.current = { id: "submitting", generation };
    setState({ job: null, error: null });
    setSubmitting(true);
    await new Promise<void>((resolve) => setTimeout(resolve, 0));
    try {
      const submitted = await submitPromptJob(input, controller.signal);
      if (activeRef.current?.generation !== generation) return;
      activeRef.current = { id: submitted.id, generation };
      setState({ job: submitted, error: null });
      setSubmitting(false);
      if (cancelRequestedRef.current) {
        cancelRequestedRef.current = false;
        try {
          applySnapshot(await cancelPromptJob(submitted.id), generation);
        } catch (caught) {
          setState((current) => ({
            ...current,
            error: jobFailureFromError(caught, "cancellation", "Prompt job cancellation failed.")
          }));
        }
        return;
      }
      connect(submitted.id, generation);
    } catch (error) {
      if (activeRef.current?.generation !== generation) return;
      activeRef.current = null;
      setSubmitting(false);
      setState({
        job: null,
        error: jobFailureFromError(error, "submission", "Prompt job submission failed.")
      });
    }
  }, [applySnapshot, closeStream, connect]);

  const resume = useCallback(async (jobId: string) => {
    closeStream();
    const generation = ++generationRef.current;
    activeRef.current = { id: jobId, generation };
    cancelRequestedRef.current = false;
    setSubmitting(false);
    setState({ job: null, error: null });
    try {
      const snapshot = await fetchPromptJob(jobId);
      if (activeRef.current?.generation !== generation) return;
      applySnapshot(snapshot, generation);
      if (snapshot.status === "idle" || snapshot.status === "loading") {
        connect(jobId, generation);
      }
    } catch (error) {
      if (activeRef.current?.generation !== generation) return;
      activeRef.current = null;
      const interrupted = error instanceof ExplorerApiError && error.httpStatus === 404;
      setState({
        job: null,
        error: jobFailureFromError(
          interrupted
            ? new Error("The background prompt job is no longer available. Retry the prompt.")
            : error,
          "submission",
          "The background prompt job is no longer available. Retry the prompt."
        )
      });
    }
  }, [applySnapshot, closeStream, connect]);

  const cancel = useCallback(async () => {
    const active = activeRef.current;
    if (!active) return;
    if (active.id === "submitting") {
      cancelRequestedRef.current = true;
      submissionRef.current?.abort();
      return;
    }
    try {
      const snapshot = await cancelPromptJob(active.id);
      applySnapshot(snapshot, active.generation);
    } catch (error) {
      setState((current) => ({
        ...current,
        error: jobFailureFromError(error, "cancellation", "Prompt job cancellation failed.")
      }));
    }
  }, [applySnapshot]);

  const reset = useCallback(() => {
    closeStream();
    generationRef.current += 1;
    cancelRequestedRef.current = false;
    activeRef.current = null;
    setSubmitting(false);
    setState({ job: null, error: null });
  }, [closeStream]);

  useEffect(() => () => {
    closeStream();
  }, [closeStream]);

  return { ...state, submit, resume, cancel, reset, submitting };
}
