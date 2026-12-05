"use client";

import { ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";

import { StepUpDialog } from "@/components/security/step-up-dialog";
import { setStepUpHandler, type StepUpBinding } from "@/lib/api/client";

type Result = boolean | string;

/**
 * Registriert den Step-up-Dialog für browserApiFetch (lib/api/client.ts): meldet das Backend
 * 403 step_up_required, öffnet sich der Dialog, und die Aktion wird nach der Bestätigung einmal
 * wiederholt. Gleichzeitige Anfragen teilen sich einen Dialog.
 *
 * Mit Bindung (1.13, 403 action_confirmation_required) bestätigt der Dialog genau eine Anfrage und
 * liefert das Einmal-Token statt true. Solche Bestätigungen werden nie geteilt: eine weitere
 * gebundene Anfrage wartet, bis der offene Dialog fertig ist, und fragt dann selbst.
 */
export function StepUpProvider({ children }: { children: ReactNode }) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [description, setDescription] = useState<string | undefined>(undefined);
  const [reason, setReason] = useState<string | undefined>(undefined);
  const [binding, setBinding] = useState<StepUpBinding | undefined>(undefined);
  const pending = useRef<Promise<Result> | null>(null);
  const pendingBound = useRef(false);
  const resolver = useRef<((result: Result) => void) | null>(null);

  const request = useCallback(async (text?: string, why?: string, bind?: StepUpBinding): Promise<Result> => {
    while (pending.current && (bind || pendingBound.current)) {
      await pending.current.catch(() => false);
    }
    if (pending.current) return pending.current;
    const promise = new Promise<Result>((resolve) => {
      resolver.current = resolve;
      setDescription(text);
      setReason(why);
      setBinding(bind);
      setOpen(true);
    });
    pending.current = promise;
    pendingBound.current = Boolean(bind);
    return promise;
  }, []);

  useEffect(() => setStepUpHandler(request), [request]);

  function done(result: Result) {
    setOpen(false);
    resolver.current?.(result);
    resolver.current = null;
    pending.current = null;
    pendingBound.current = false;
    // Sitzungsort bestätigt (1.12.1/1.13): serverseitig geladene Daten waren bis dahin gesperrt
    if (result && reason === "location_changed") router.refresh();
  }

  return (
    <>
      {children}
      <StepUpDialog open={open} onDone={done} description={description} reason={reason} binding={binding} />
    </>
  );
}
