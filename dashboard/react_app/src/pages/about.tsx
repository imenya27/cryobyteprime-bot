import { Shell } from "@/components/dashboard/shell";
import { BookOpen, Terminal, Shield, Zap } from "lucide-react";

export default function About() {
  return (
    <Shell title="Reference Guide" eyebrow="About">
      <div className="max-w-4xl mx-auto space-y-8">
        <div className="bg-card border border-border/50 rounded-xl p-8">
          <h2 className="text-2xl font-bold mb-4 flex items-center gap-3">
            <Terminal className="text-primary w-6 h-6" />
            R75 Control Room
          </h2>
          <p className="text-muted-foreground leading-relaxed mb-6">
            The R75 Control Room is the primary operator interface for the Deriv V75 algorithmic trading strategy. 
            It provides real-time visibility into signal generation, trade execution, data warehouse health, and infrastructure posture.
          </p>
          
          <div className="grid sm:grid-cols-2 gap-6 mt-8">
            <div className="bg-muted/20 border border-border/50 p-4 rounded-lg">
              <h3 className="font-semibold flex items-center gap-2 mb-2"><Zap className="w-4 h-4 text-[#00e5a0]" /> Fast & Dense</h3>
              <p className="text-sm text-muted-foreground">Designed for quick scanning and high information density. Everything important is one click away.</p>
            </div>
            <div className="bg-muted/20 border border-border/50 p-4 rounded-lg">
              <h3 className="font-semibold flex items-center gap-2 mb-2"><Shield className="w-4 h-4 text-primary" /> Authoritative</h3>
              <p className="text-sm text-muted-foreground">Direct controls for kill switches, pausing execution, and healing data gaps.</p>
            </div>
          </div>
        </div>

        <div>
          <h3 className="text-xl font-bold mb-4 flex items-center gap-2">
            <BookOpen className="w-5 h-5 text-primary" />
            Glossary
          </h3>
          <div className="grid gap-4">
            {[
              { term: "Gap Audit", def: "Checking historical candle sequences for missing data points that could break model calculations." },
              { term: "Frame", def: "A specific timeframe (e.g., M1, M5, H1) of candle data maintained in the warehouse." },
              { term: "Signal Pipeline", def: "The flow of trade ideas from generation through filtering to confirmation or rejection." },
              { term: "Consumer Lag", def: "The difference between the latest available data and what the system has processed." }
            ].map((item, i) => (
              <div key={i} className="bg-card border border-border/50 rounded-lg p-4 flex flex-col sm:flex-row gap-2 sm:gap-6">
                <div className="sm:w-48 font-mono text-sm text-primary shrink-0">{item.term}</div>
                <div className="text-sm text-muted-foreground">{item.def}</div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </Shell>
  );
}
