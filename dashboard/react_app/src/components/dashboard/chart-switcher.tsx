import { useState } from "react";
import { ChartCard } from "./chart-card";

interface ChartOption {
  id: string;
  label: string;
  component: React.ReactNode;
}

interface ChartSwitcherProps {
  title: string;
  options: ChartOption[];
  defaultOptionId?: string;
  className?: string;
}

export function ChartSwitcher({ title, options, defaultOptionId, className }: ChartSwitcherProps) {
  const [activeId, setActiveId] = useState(defaultOptionId || options[0]?.id);

  const activeOption = options.find(o => o.id === activeId);

  return (
    <ChartCard 
      title={title} 
      className={className}
      action={
        <select 
          className="bg-input border border-border rounded-md px-2 py-1 text-xs font-medium focus:ring-1 focus:ring-primary outline-none cursor-pointer"
          value={activeId}
          onChange={(e) => setActiveId(e.target.value)}
        >
          {options.map((opt) => (
            <option key={opt.id} value={opt.id}>{opt.label}</option>
          ))}
        </select>
      }
    >
      {activeOption?.component}
    </ChartCard>
  );
}
