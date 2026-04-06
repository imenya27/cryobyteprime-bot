import { useCallback, useEffect, useState } from "react";
import { fetchSession, SessionInfo } from "./api";

export function useSession() {
  const [session, setSession] = useState<SessionInfo | null>(null);
  const [isLoading, setIsLoading] = useState(true);

  const refresh = useCallback(async () => {
    setIsLoading(true);
    try {
      const data = await fetchSession(true);
      setSession(data);
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    let isMounted = true;
    fetchSession()
      .then((data) => {
        if (isMounted) setSession(data);
      })
      .finally(() => {
        if (isMounted) setIsLoading(false);
      });
    return () => {
      isMounted = false;
    };
  }, []);

  return { session, isLoading, refresh };
}
