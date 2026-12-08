import { Suspense } from "react";

import { ApiStatus } from "./api-status";
import { AskClient } from "./ask-client";

export default function Home() {
  return (
    <AskClient
      statusSlot={
        <Suspense
          fallback={
            <span className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full border border-slate-200 bg-white px-2.5 py-1 text-xs text-slate-400 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-500">
              API…
            </span>
          }
        >
          <ApiStatus />
        </Suspense>
      }
    />
  );
}
