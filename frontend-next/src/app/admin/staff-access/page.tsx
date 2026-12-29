// Copyright (c) 2024 Streetlives, Inc.
//
// Use of this source code is governed by an MIT-style
// license that can be found in the LICENSE file or at
// https://opensource.org/licenses/MIT.

"use client";

import { useEffect, useState } from "react";

interface Access {
  timestamp: string;
  staff: string;
  method: string;
  path: string;
}

export default function StaffAccessPage() {
  const [entries, setEntries] = useState<Access[] | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    fetch("/api/admin/staff/access", { cache: "no-store" })
      .then((res) => (res.ok ? res.json() : Promise.reject()))
      .then(setEntries)
      .catch(() => setFailed(true));
  }, []);

  return (
    <section>
      <h2 className="text-lg font-semibold mb-1">Staff access</h2>
      <p className="text-sm text-neutral-500 dark:text-neutral-400 mb-5">
        Who opened chat records or handled requests. Repeat views within 5 minutes count once.
      </p>
      {failed && (
        <p role="alert" className="text-sm text-red-600 dark:text-red-400">
          Couldn&apos;t load the records. Refresh to try again.
        </p>
      )}
      {entries?.length === 0 && <p className="text-sm text-neutral-500">Nothing recorded yet.</p>}
      {!!entries?.length && (
        <table className="w-full text-sm text-left bg-white dark:bg-neutral-900 rounded-xl">
          <thead>
            <tr className="border-b border-neutral-200 dark:border-neutral-800">
              <th className="p-3">When</th>
              <th className="p-3">Who</th>
              <th className="p-3">Record</th>
            </tr>
          </thead>
          <tbody>
            {entries.map((e, i) => (
              <tr key={i} className="border-b border-neutral-100 dark:border-neutral-800">
                <td className="p-3 whitespace-nowrap">{new Date(e.timestamp).toLocaleString()}</td>
                <td className="p-3">{e.staff}</td>
                <td className="p-3 break-all">
                  {e.method === "GET" ? "Opened" : "Changed"} {e.path.replace("/admin/api/", "")}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
