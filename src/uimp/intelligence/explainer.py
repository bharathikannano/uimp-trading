"""Decision Explainer — generates plain-text reasoning for trading decisions."""

from typing import List


class DecisionExplainer:
    """Explains why a signal fired or was blocked, in plain English."""

    def explain_signal(self, signal: dict, market_context: dict) -> str:
        """Generate a plain-text explanation of a signal."""
        if not signal:
            return "No signal generated — market conditions don't meet entry criteria."

        direction = signal.get('direction', signal.get('dir', 'UNKNOWN'))
        entry_type = signal.get('type', signal.get('entry_type', 'UNKNOWN'))
        score = signal.get('score', 0)
        regime = market_context.get('regime', 'UNKNOWN')

        lines = []
        lines.append(f"📊 **Signal: {direction} {entry_type}**")
        lines.append("")
        lines.append(f"**Confidence:** {score:.0f}/100")
        lines.append(f"**Regime:** {regime}")
        lines.append("")

        # Score breakdown
        lines.append("**Why this signal fired:**")
        contributions = self._extract_score_contributions(signal, market_context)
        for label, value, max_val in contributions:
            if value > 0:
                lines.append(f"- ✅ {label}: +{value:.0f} (of {max_val})")

        # Risk factors
        risks = self._identify_risks(signal, market_context)
        if risks:
            lines.append("")
            lines.append("**Risk factors to watch:**")
            for risk in risks:
                lines.append(f"- ⚠️ {risk}")

        # Entry/Exit plan
        entry = signal.get('entry', signal.get('entry_price', 0))
        sl = signal.get('sl', signal.get('stop_loss', 0))
        tp1 = signal.get('tp1', 0)
        tp2 = signal.get('tp2', 0)
        if entry and sl:
            lines.append("")
            lines.append(f"**Plan:** Entry @ {entry:.2f}, SL @ {sl:.2f}")
            if tp1:
                lines.append(f"  - TP1 @ {tp1:.2f} (50% exit)")
            if tp2:
                lines.append(f"  - TP2 @ {tp2:.2f} (25% exit)")

        return '\n'.join(lines)

    def explain_block(self, block_reasons: List[str], context: dict) -> str:
        """Explain why a signal was blocked."""
        lines = ["🚫 **Signal Blocked**", ""]
        lines.append("**Reasons:**")
        for reason in block_reasons:
            lines.append(f"- {reason}")

        lines.append("")
        lines.append("**To unblock:**")
        for reason in block_reasons:
            tip = self._unblock_tip(reason)
            if tip:
                lines.append(f"- {tip}")

        return '\n'.join(lines)

    def _extract_score_contributions(self, signal: dict, ctx: dict) -> List[tuple]:
        """Extract individual score contributions for display."""
        contribs = []

        # Try to extract from signal metadata
        if 'score_breakdown' in signal:
            for key, val in signal['score_breakdown'].items():
                contribs.append((key, val, 20))
        else:
            # Approximate from available fields
            score = signal.get('score', 0)
            conf = signal.get('conf', signal.get('confluence', 0))
            contribs = [
                ("Confidence score", score, 100),
                ("Confluence factors", conf * 5, 50),
            ]
        return contribs

    def _identify_risks(self, signal: dict, ctx: dict) -> List[str]:
        """Identify risk factors in the current setup."""
        risks = []
        regime = (ctx.get('regime') or '').upper()
        vix = ctx.get('vix', 0) or 0
        time_hhmm = ctx.get('time_hhmm', 0) or 0

        if regime == 'EVENT' or regime == 'PRE_EXPIRY':
            risks.append("Event/expiry regime — IV crush risk after announcements")
        if vix > 18:
            risks.append(f"Elevated VIX ({vix:.1f}) — wider stops, smaller size")
        if vix > 20:
            risks.append("PANIC regime — consider waiting")
        if 1130 <= time_hhmm <= 1300:
            risks.append("Midday dead zone — lower volume, more whipsaws")
        if time_hhmm and time_hhmm < 945:
            risks.append("Opening volatility — wait for direction confirmation")
        if signal.get('score', 100) < 65:
            risks.append("Marginal score — tighter stop recommended")

        return risks

    def _unblock_tip(self, reason: str) -> str:
        """Generate a tip for how to address a block reason."""
        reason_lower = reason.lower()
        if 'score' in reason_lower or 'confidence' in reason_lower:
            return "Wait for higher-confidence setup, or lower min_score threshold"
        if 'time' in reason_lower or 'session' in reason_lower:
            return "Wait for active session window (09:30-11:30 or 13:30-15:20)"
        if 'cooldown' in reason_lower or 'loss' in reason_lower:
            return "Loss-streak cooldown — wait for next bar"
        if 'vix' in reason_lower:
            return "VIX too high — wait for volatility to normalize"
        if 'regime' in reason_lower:
            return "Wrong regime for this setup — wait for trending conditions"
        return ""


__all__ = ['DecisionExplainer']
