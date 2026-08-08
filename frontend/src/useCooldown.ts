import { useCallback, useEffect, useState } from "react";

/** Counts down the seconds of a Retry-After. */
export function useCooldown(): [number, (seconds: number) => void] {
  const [seconds, setSeconds] = useState(0);

  useEffect(() => {
    if (seconds <= 0) return;
    const timer = setTimeout(() => setSeconds(seconds - 1), 1000);
    return () => clearTimeout(timer);
  }, [seconds]);

  const start = useCallback((value: number) => setSeconds(value), []);
  return [seconds, start];
}
