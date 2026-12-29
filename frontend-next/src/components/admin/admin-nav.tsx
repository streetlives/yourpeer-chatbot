// Copyright (c) 2024 Streetlives, Inc.
//
// Use of this source code is governed by an MIT-style
// license that can be found in the LICENSE file or at
// https://opensource.org/licenses/MIT.

"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  LayoutDashboard,
  BarChart3,
  MessageSquare,
  MapPin,
  Database,
  FlaskConical,
  Cpu,
  HeartHandshake,
  ShieldCheck,
} from "lucide-react";
import { useStaff } from "./admin-auth-guard";

const NAV_ITEMS = [
  { href: "/admin/overview", label: "Overview", icon: LayoutDashboard },
  { href: "/admin/metrics", label: "Metrics", icon: BarChart3 },
  { href: "/admin/conversations", label: "Conversations", icon: MessageSquare },
  { href: "/admin/locations", label: "Locations", icon: MapPin },
  { href: "/admin/queries", label: "Query Log", icon: Database },
  { href: "/admin/evals", label: "Evals", icon: FlaskConical },
  { href: "/admin/models", label: "Model Analysis", icon: Cpu },
  { href: "/admin/staff-access", label: "Staff Access", icon: ShieldCheck },
];
const HANDOFFS = { href: "/admin/handoffs", label: "Handoffs", icon: HeartHandshake };

export function AdminNav() {
  const pathname = usePathname();
  const staff = useStaff();
  const items = [
    ...(staff.role === "admin" ? NAV_ITEMS : []),
    ...(staff.handoffs_enabled ? [HANDOFFS] : []),
  ];

  return (
    <nav className="flex gap-1 border-b border-neutral-200 dark:border-neutral-800 mb-6">
      {items.map((item) => {
        const isActive = pathname === item.href;
        return (
          <Link
            key={item.href}
            href={item.href}
            aria-current={isActive ? "page" : undefined}
            className={`flex items-center gap-1.5 px-4 py-2.5 text-sm font-medium border-b-2 -mb-px transition-colors ${
              isActive
                ? "border-amber-400 text-neutral-900 dark:text-neutral-100"
                : "border-transparent text-neutral-500 dark:text-neutral-400 hover:text-neutral-700 dark:hover:text-neutral-200"
            }`}
          >
            <item.icon size={16} />
            {item.label}
          </Link>
        );
      })}
    </nav>
  );
}
