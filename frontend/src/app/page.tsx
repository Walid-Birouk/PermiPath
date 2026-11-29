import { Suspense } from "react";

import { ApiStatus } from "./api-status";
import { AskClient } from "./ask-client";

export default function Home() {
  return (
    <main className="mx-auto flex min-h-screen w-full max-w-3xl flex-col justify-between gap-8 px-5 py-10 sm:px-8">
      <AskClient />
      <div className="flex justify-end">
        <Suspense fallback={<p className="text-xs text-zinc-400">API: …</p>}>
          <ApiStatus />
        </Suspense>
      </div>
    </main>
  );
}
