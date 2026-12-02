"""
Slack Notification Module
Sends formatted notifications to Slack channels
Matches Chrome extension format for Workflow Builder compatibility
"""

import requests
import logging
import time
from typing import Dict, List, Optional
from datetime import datetime

logger = logging.getLogger(__name__)


class SlackNotifier:
    """Handles sending notifications to Slack (Workflow Builder compatible)"""
    
    # Slack Workflow Builder rejects messages above its size limit, so long messages are split
    MAX_MESSAGE_CHARS = 3000
    PART_DELAY_SECONDS = 2
    MAX_SUMMARY_CHARS = 110
    
    def __init__(self, webhook_url: str, default_channel: str = "#defect-notifications", config: Dict = None):
        self.webhook_url = webhook_url
        self.default_channel = default_channel
        self.config = config or {}
        self.dashboard_url = self.config.get('dashboard', {}).get('public_url', '') if config else ''
    
    def _split_blocks(self, message: str) -> List[str]:
        """
        Split a message into logical blocks (separated by blank lines) so a defect entry
        is never cut in half. Separator lines and component headers are glued to the block
        that follows them, and "... and N more" lines to the block before them.
        """
        blocks: List[str] = []
        glue_to_next = ""
        for raw in message.split("\n\n"):
            block = raw.strip("\n")
            if not block:
                continue
            first = block.lstrip()[:1]
            if block.startswith("...") and blocks:
                blocks[-1] += "\n\n" + block
                continue
            if first in ("━", "📦", "📋"):
                glue_to_next += block + "\n\n"
                # a block that is only a separator/header waits for its content;
                # a header followed by content in the same block is complete
                if "\n" in block and not set(block) <= {"━"}:
                    blocks.append(glue_to_next.rstrip("\n"))
                    glue_to_next = ""
                continue
            blocks.append(glue_to_next + block)
            glue_to_next = ""
        if glue_to_next:
            blocks.append(glue_to_next.rstrip("\n"))
        return blocks
    
    def _split_message(self, message: str) -> List[str]:
        """Split a message into chunks <= MAX_MESSAGE_CHARS, keeping logical blocks intact"""
        chunks, current = [], ""
        for block in self._split_blocks(message):
            # A single oversized block is cut on line boundaries as a last resort
            pieces = [block]
            if len(block) > self.MAX_MESSAGE_CHARS:
                pieces, buf = [], ""
                for line in block.splitlines(keepends=True):
                    while len(line) > self.MAX_MESSAGE_CHARS:
                        if buf:
                            pieces.append(buf)
                            buf = ""
                        pieces.append(line[:self.MAX_MESSAGE_CHARS])
                        line = line[self.MAX_MESSAGE_CHARS:]
                    if len(buf) + len(line) > self.MAX_MESSAGE_CHARS:
                        pieces.append(buf)
                        buf = ""
                    buf += line
                if buf:
                    pieces.append(buf)
            for piece in pieces:
                sep = "\n\n" if current else ""
                if current and len(current) + len(sep) + len(piece) > self.MAX_MESSAGE_CHARS:
                    chunks.append(current)
                    current, sep = "", ""
                current += sep + piece
        if current:
            chunks.append(current)
        return chunks
    
    def _post_message(self, message: str):
        """
        Post a message to the webhook, splitting it into several posts if it is too long.
        Parts are sent sequentially with a short delay so Slack Workflow Builder, which
        handles each trigger independently, delivers them in order.
        """
        chunks = self._split_message(message)
        for i, chunk in enumerate(chunks, 1):
            if len(chunks) > 1:
                chunk = f"(part {i}/{len(chunks)})\n{chunk}"
            response = requests.post(self.webhook_url, json={"message": chunk}, timeout=10)
            response.raise_for_status()
            if i < len(chunks):
                time.sleep(self.PART_DELAY_SECONDS)
    
    def send_defect_notification(self, results: Dict, component_channels: Optional[Dict] = None) -> bool:
        """
        Send SINGLE grouped defect notification to Slack
        Matches Chrome extension format exactly - one notification with all components and SOE defects
        """
        try:
            if component_channels is None:
                component_channels = {}
            
            # Send single grouped notification (matches Chrome extension)
            self._send_grouped_notification(results)
            
            logger.info("✅ Slack notification sent successfully")
            return True
            
        except Exception as e:
            logger.error(f"Error sending Slack notification: {e}")
            return False
    
    def _send_grouped_notification(self, results: Dict):
        """
        Send SINGLE grouped notification with all components and SOE defects
        Matches Chrome extension format exactly
        """
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S IST')
        
        # Get data source and fetch timestamp from results
        data_source = results.get("data_source", "unknown")
        fetch_timestamp = results.get("fetch_timestamp", timestamp)
        
        # Get components with untriaged defects
        components_data = results.get("components", {})
        total_untriaged = results.get("total_untriaged", 0)
        
        # Get SOE defects
        soe_data = results.get("soe_triage", {})
        soe_defects = soe_data.get("defects", []) if soe_data else []
        
        # Build message
        if total_untriaged == 0 and len(soe_defects) == 0:
            # No defects at all
            self._send_no_defects_notification(results)
            return
        
        # Get all component defect IDs to check for duplicates with SOE
        # Convert to int to ensure type consistency
        component_defect_ids = set()
        for component_data in components_data.values():
            for defect in component_data.get("defects", []):
                if defect.get("is_untriaged", True):
                    defect_id = defect.get('id')
                    # Ensure consistent type (int)
                    if isinstance(defect_id, str):
                        defect_id = int(defect_id)
                    component_defect_ids.add(defect_id)
        
        # Filter out SOE defects that are already in component defects
        unique_soe_defects = []
        for d in soe_defects:
            soe_id = d.get('id')
            # Ensure consistent type (int)
            if isinstance(soe_id, str):
                soe_id = int(soe_id)
            if soe_id not in component_defect_ids:
                unique_soe_defects.append(d)
        
        # Debug logging
        logger.info(f"Component defect IDs: {component_defect_ids}")
        logger.info(f"SOE defect IDs: {[d.get('id') for d in soe_defects]}")
        logger.info(f"Unique SOE defects: {len(unique_soe_defects)} out of {len(soe_defects)}")
        
        # Calculate total unique defects
        total_defects = total_untriaged + len(unique_soe_defects)
        defect_word = "Defect" if total_defects == 1 else "Defects"
        
        header = f"⚠️ {total_defects} Untriaged {defect_word}\n\n"
        header += f"Found {total_defects} untriaged {defect_word.lower()} across {len(components_data)} component(s).\n\n"
        header += "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        
        footer = ""
        if self.dashboard_url:
            footer += f"\n\n📊 View Dashboard: {self.dashboard_url}"
        data_indicator = "🔄 Fresh Data" if data_source == "fresh" else "📦 Cached Data"
        footer += f"\n\n{data_indicator} | Last Updated: {fetch_timestamp}"
        prefix = ""
        if data_source == "cached":
            prefix = "⚠️ IBM RTC is unreachable - showing cached data, which may be outdated.\n\n"
        
        # Always send ONE message: use the richest level of detail that fits the size limit.
        # (per-component defects, SOE defects, compact, ids-only)
        limit = self.config.get('slack', {}).get('max_message_chars', self.MAX_MESSAGE_CHARS)
        levels = [
            (3, 5, "full"),     # original format
            (3, 3, "compact"),  # link + shortened summary + one details line
            (2, 2, "compact"),
            (3, 3, "mini"),     # one line per defect: id, short summary, tag (no links)
            (2, 2, "mini"),
            (1, 1, "mini"),
            (5, 5, "ids"),      # ids only
        ]
        for per_component, soe_count, mode in levels:
            body, truncated = self._build_grouped_body(
                components_data, soe_defects, per_component, soe_count, mode)
            if truncated and mode != "full":
                body += "\nℹ️ Showing only the top defects per component - open the dashboard for the full list.\n"
            message = prefix + header + body + footer
            if len(message) <= limit:
                break
        
        # Send to Slack using simple format (Workflow Builder compatible)
        # (only splits as a last resort if even the smallest level exceeds the limit)
        self._post_message(message)
        logger.info(f"✅ Sent grouped notification: {total_defects} total defects ({len(message)} chars)")
    
    @staticmethod
    def _rtc_link(defect_id) -> str:
        return f"https://wasrtc.hursley.ibm.com:9443/jazz/web/projects/WS-CD#action=com.ibm.team.workitem.viewWorkItem&id={defect_id}"
    
    def _build_grouped_body(self, components_data: Dict, soe_defects: List, per_component: int,
                            soe_count: int, mode: str):
        """Build the component + SOE sections. mode: full | compact | mini | ids.
        Returns (text, truncated_anything)."""
        message = ""
        truncated = False
        compact = mode == "compact"
        mini = mode == "mini"
        ids_only = mode == "ids"
        
        # Add defects grouped by component
        for component_index, (component_name, component_data) in enumerate(components_data.items()):
            untriaged_defects = [d for d in component_data.get("defects", []) if d.get("is_untriaged", True)]
            component_defect_count = len(untriaged_defects)
            
            if component_defect_count == 0:
                continue
            
            count_label = f"{component_defect_count} {('defect' if component_defect_count == 1 else 'defects')}"
            defects_to_show = untriaged_defects[:per_component]
            
            if ids_only:
                ids = ", ".join(f"#{d.get('id', 'N/A')}" for d in defects_to_show)
                more = f" +{component_defect_count - len(defects_to_show)} more" if component_defect_count > len(defects_to_show) else ""
                message += f"📦 {component_name} ({count_label}): {ids}{more}\n"
                truncated = truncated or bool(more)
                continue
            
            if mini:
                message += f"📦 {component_name} ({count_label})\n"
                for defect in defects_to_show:
                    summary_text = str(defect.get('summary', 'N/A')).replace("<br/>", "").replace("Test Failure: ", "").strip()
                    if len(summary_text) > 70:
                        summary_text = summary_text[:70].rstrip() + "..."
                    tag = defect.get('suggested_tag')
                    tag_text = f" [{tag}]" if tag and tag != 'unknown' else ""
                    dup = defect.get('duplicate_info')
                    dup_text = f" (dup of #{dup.get('duplicate_id')})" if dup and dup.get('is_duplicate') else ""
                    message += f"  • #{defect.get('id', 'N/A')}: {summary_text}{tag_text}{dup_text}\n"
                if component_defect_count > per_component:
                    truncated = True
                    message += f"  ... +{component_defect_count - per_component} more\n"
                message += "\n"
                continue
            
            message += f"📦 {component_name} ({count_label})\n\n"
            
            for index, defect in enumerate(defects_to_show):
                defect_id = defect.get('id', 'N/A')
                
                if compact:
                    summary_text = str(defect.get('summary', 'N/A')).replace("<br/>", "").strip()
                    if len(summary_text) > self.MAX_SUMMARY_CHARS:
                        summary_text = summary_text[:self.MAX_SUMMARY_CHARS].rstrip() + "..."
                    message += f"{index + 1}. Defect #{defect_id}: {self._rtc_link(defect_id)}\n"
                    message += f"   {summary_text}\n"
                    details = []
                    duplicate_info = defect.get('duplicate_info')
                    if duplicate_info and duplicate_info.get('is_duplicate'):
                        similarity_pct = int(duplicate_info.get('similarity', 0.0) * 100)
                        details.append(f"🔄 Possible duplicate of #{duplicate_info.get('duplicate_id')} ({similarity_pct}%)")
                    suggested_tag = defect.get('suggested_tag')
                    if suggested_tag and suggested_tag != 'unknown':
                        confidence_pct = int(defect.get('suggestion_confidence', 0.0) * 100)
                        details.append(f"🤖 {suggested_tag} ({confidence_pct}%)")
                    if details:
                        message += f"   {' | '.join(details)}\n"
                else:
                    message += f"{index + 1}. Defect #{defect_id}: {self._rtc_link(defect_id)}\n"
                    message += f"   Summary: {defect.get('summary', 'N/A')}\n"
                    
                    # Add duplicate detection info if available
                    duplicate_info = defect.get('duplicate_info')
                    if duplicate_info and duplicate_info.get('is_duplicate'):
                        dup_id = duplicate_info.get('duplicate_id')
                        similarity_pct = int(duplicate_info.get('similarity', 0.0) * 100)
                        message += f"   🔄 Possible Duplicate of #{dup_id} ({similarity_pct}% similar): {self._rtc_link(dup_id)}\n"
                    
                    # Add AI-suggested tag if available
                    suggested_tag = defect.get('suggested_tag')
                    if suggested_tag and suggested_tag != 'unknown':
                        confidence_pct = int(defect.get('suggestion_confidence', 0.0) * 100)
                        reasoning = defect.get('suggestion_reasoning', '')
                        # Use raw tag name (e.g., test_bug, product_bug, infrastructure_bug)
                        message += f"   🤖 Suggested Tag: {suggested_tag} ({confidence_pct}% confidence)\n"
                        if reasoning:
                            message += f"   💡 Reason: {reasoning}\n"
                
                if index < len(defects_to_show) - 1:
                    message += "\n"
            
            if component_defect_count > per_component:
                truncated = True
                message += f"\n... and {component_defect_count - per_component} more defect(s) for {component_name}\n"
            
            # Add separator between components
            if component_index < len(components_data) - 1 or len(soe_defects) > 0:
                message += "\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        
        # Add SOE Triage overdue defects section if available (show all, even if duplicates)
        if soe_defects:
            if ids_only or mini:
                ids = ", ".join(f"#{d.get('id', 'N/A')}" for d in soe_defects[:soe_count])
                more = f" +{len(soe_defects) - soe_count} more" if len(soe_defects) > soe_count else ""
                message += f"\n📋 SOE Triage Overdue ({len(soe_defects)}): {ids}{more}\n"
                truncated = truncated or bool(more)
                return message, truncated
            
            message += f"📋 SOE Triage Overdue Defects ({len(soe_defects)})\n\n"
            soe_defects_to_show = soe_defects[:soe_count]
            
            for index, defect in enumerate(soe_defects_to_show):
                defect_id = defect.get('id', 'N/A')
                message += f"{index + 1}. Defect #{defect_id}: {self._rtc_link(defect_id)}\n"
                if compact:
                    summary_text = str(defect.get('summary', 'N/A')).strip()
                    if len(summary_text) > self.MAX_SUMMARY_CHARS:
                        summary_text = summary_text[:self.MAX_SUMMARY_CHARS].rstrip() + "..."
                    message += f"   {summary_text}\n"
                    message += f"   {defect.get('functionalArea', 'N/A')} | Owner: {defect.get('ownedBy', 'Unassigned')} | Created: {defect.get('creationDate', 'N/A')}\n"
                else:
                    message += f"   Summary: {defect.get('summary', 'N/A')}\n"
                    message += f"   Functional Area: {defect.get('functionalArea', 'N/A')}\n"
                    message += f"   Filed Against: {defect.get('filedAgainst', 'N/A')}\n"
                    message += f"   Owner: {defect.get('ownedBy', 'Unassigned')}\n"
                    message += f"   Created: {defect.get('creationDate', 'N/A')}\n"
                
                if index < len(soe_defects_to_show) - 1:
                    message += "\n"
            
            if len(soe_defects) > soe_count:
                truncated = True
                message += f"\n... and {len(soe_defects) - soe_count} more SOE overdue defect(s)\n"
        
        return message, truncated
    
    def _send_no_defects_notification(self, results: Dict):
        """Send notification when no untriaged defects found (Chrome extension format)"""
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S IST')
        
        # Get data source and fetch timestamp from results
        data_source = results.get("data_source", "unknown")
        fetch_timestamp = results.get("fetch_timestamp", timestamp)
        
        # Get list of components checked
        components = list(results.get("components", {}).keys())
        component_list = ", ".join(components) if components else "all components"
        
        # Add data source indicator
        data_indicator = "🔄 Fresh Data" if data_source == "fresh" else "📦 Cached Data"
        
        message = f"✅ No Untriaged Defects\n\n"
        message += f"Great job! There are currently no untriaged defects for {component_list}.\n\n"
        message += f"{data_indicator} | Last Updated: {fetch_timestamp}"
        
        payload = {"message": message}
        
        response = requests.post(self.webhook_url, json=payload, timeout=10)
        response.raise_for_status()
        logger.info("✅ Sent 'no defects' notification")
    
    def _fit_to_one_message(self, build) -> str:
        """Build a message at increasing condensation levels (0 = full .. 3 = totals only)
        and return the richest one that fits the size limit."""
        limit = self.config.get('slack', {}).get('max_message_chars', self.MAX_MESSAGE_CHARS)
        for level in range(4):
            message = build(level)
            if len(message) <= limit:
                break
        return message
    
    def _format_insights_compact(self, insights: Dict, level: int) -> str:
        """Condensed insights. level 1: ids on one line per kind; 2: counts per component; 3: totals only."""
        by_component = insights.get("by_component") or {"": insights}
        message = "💡 Insights:\n"
        total_groups = total_old = 0
        has_duplicates = has_rare = False
        
        for component, comp_insights in by_component.items():
            dups = comp_insights.get("duplicates") or []
            rare = comp_insights.get("rare_defects") or []
            if not dups and not rare:
                continue
            has_duplicates = has_duplicates or bool(dups)
            has_rare = has_rare or bool(rare)
            total_groups += len(dups)
            total_old += len(rare)
            if level >= 3:
                continue
            
            name = f"📦 {component}" if component else "•"
            if level == 2:
                parts = []
                if dups:
                    parts.append(f"{len(dups)} duplicate group(s)")
                if rare:
                    parts.append(f"{len(rare)} old defect(s)")
                message += f"{name}: {', '.join(parts)}\n"
                continue
            
            if component:
                message += f"\n{name}:\n"
            for group in dups[:2]:
                ids = [group["main_defect"]["id"]] + [d["id"] for d in group.get("similar_defects") or []]
                message += f"  • Duplicates: {', '.join(f'#{i}' for i in ids)}\n"
            if len(dups) > 2:
                message += f"  • ... +{len(dups) - 2} more duplicate group(s)\n"
            if rare:
                shown = ", ".join(f"#{d['id']}" for d in rare[:5])
                more = f" +{len(rare) - 5} more" if len(rare) > 5 else ""
                message += f"  • Old / no recurrence ({len(rare)}): {shown}{more}\n"
        
        if level >= 3:
            message += f"• {total_groups} duplicate group(s), {total_old} old defect(s) across the team\n"
        elif total_groups == 0 and total_old == 0:
            message += "• No specific insights available\n"
        
        if has_duplicates:
            message += "\nℹ️ _If a defect is a duplicate, return it as a duplicate of the appropriate defect and then cancel it._\n"
        if has_rare:
            message += "ℹ️ _If a defect is invalid or hasn't occurred in a month, cancel it as unreproducible._\n"
        message += "\n🔗 View defects in RTC: https://wasrtc.hursley.ibm.com:9443/jazz/web/projects/WS-CD\n"
        return message
    
    def send_dashboard_notification(self, dashboard_url: str, summary: Dict, insights: Optional[Dict] = None):
        """Send weekly dashboard notification with optional insights"""
        try:
            timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S IST')
            
            def build(level: int) -> str:
                message = "📊 Weekly Defect Dashboard\n\n"
                message += "Weekly Summary:\n"
                message += f"• Total Defects: {summary.get('total', 0)}\n"
                message += f"• Untriaged: {summary.get('untriaged', 0)}\n"
                message += f"• Week-over-Week Change: {summary.get('trend', 'N/A')}\n\n"
                
                # Add insights if provided
                if insights:
                    message += self._format_insights(insights) if level == 0 else self._format_insights_compact(insights, level)
                
                if level > 0:
                    message += "ℹ️ Condensed - see the dashboard for the full lists.\n"
                message += f"📊 View Full Dashboard: {dashboard_url}\n\n"
                message += f"Generated: {timestamp}"
                return message
            
            self._post_message(self._fit_to_one_message(build))
            
            logger.info("✅ Dashboard notification sent to Slack")
            return True
            
        except Exception as e:
            logger.error(f"Error sending dashboard notification: {e}")
            return False
    
    def send_team_dashboard_notification(self, dashboard_url: str, summary: Dict, insights: Dict, team_name: str, components: list):
        """Send team-specific weekly dashboard notification with insights"""
        try:
            timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S IST')
            component_breakdown = summary.get('components', [])
            
            def build(level: int) -> str:
                message = f"📊 Weekly Defect Dashboard - {team_name}\n\n"
                
                # Component-wise summary with tag breakdown
                if component_breakdown:
                    message += "📦 Component Summary:\n"
                    if level >= 3:
                        total = sum(c['total'] for c in component_breakdown)
                        untriaged = sum(c['untriaged'] for c in component_breakdown)
                        message += f"• {len(component_breakdown)} components: {total} defects ({untriaged} untriaged)\n"
                    for comp in component_breakdown if level < 3 else []:
                        test = comp.get('test_bugs', 0)
                        product = comp.get('product_bugs', 0)
                        infra = comp.get('infra_bugs', 0)
                        if level == 0:
                            # Main line with total and untriaged, tag breakdown on next line
                            message += f"• {comp['name']}: {comp['total']} defects ({comp['untriaged']} untriaged)\n"
                            message += f"  Tags: {test} test_bug, {product} product_bug, {infra} infrastructure_bug\n"
                        else:
                            message += (f"• {comp['name']}: {comp['total']} ({comp['untriaged']} untriaged)"
                                        f" - {test} test, {product} product, {infra} infra\n")
                    message += "\n"
                
                # Add insights
                message += self._format_insights(insights) if level == 0 else self._format_insights_compact(insights, level)
                
                if level > 0:
                    message += "ℹ️ Condensed - see the dashboard for the full lists.\n"
                message += f"📊 View Full Dashboard: {dashboard_url}\n\n"
                message += f"Generated: {timestamp}"
                return message
            
            self._post_message(self._fit_to_one_message(build))
            
            logger.info(f"✅ Team dashboard notification sent for {team_name}")
            return True
            
        except Exception as e:
            logger.error(f"Error sending team dashboard notification: {e}")
            return False
    
    def _format_insights(self, insights: Dict) -> str:
        """Format insights for Slack message, organized by component"""
        message = "💡 Best Practices & Insights:\n"
        
        # Check if we have component-organized insights
        by_component = insights.get("by_component", {})
        
        has_duplicates = False
        has_rare = False

        if by_component:
            # Display insights organized by component
            for component, comp_insights in by_component.items():
                has_insights = False
                component_message = ""
                
                # Duplicate defects for this component
                if comp_insights.get("duplicates") and len(comp_insights["duplicates"]) > 0:
                    has_insights = True
                    has_duplicates = True
                    for group in comp_insights["duplicates"][:10]:  # Show up to 10 duplicate groups per component
                        defect_ids = [group["main_defect"]["id"]]
                        if group.get("similar_defects"):
                            defect_ids.extend([d["id"] for d in group["similar_defects"]])
                        
                        defect_links = ", ".join([f"#{id}" for id in defect_ids])
                        component_message += f"  • Defects {defect_links} are duplicates\n"
                
                # Rare/old defects for this component
                if comp_insights.get("rare_defects") and len(comp_insights["rare_defects"]) > 0:
                    has_insights = True
                    has_rare = True
                    for defect in comp_insights["rare_defects"][:15]:  # Show up to 15 rare defects per component
                        age_info = defect.get("age_info", "old defect")
                        build_count = defect.get("build_count", 1)
                        defect_id = defect['id']
                        build_info = f", seen {build_count} time{'s' if build_count > 1 else ''}" if build_count > 0 else ""
                        component_message += f"  • Defect #{defect_id} (last seen {age_info}, no recent recurrence{build_info})\n"

                # Only add component section if it has insights
                if has_insights:
                    message += f"\n📦 {component}:\n"
                    message += component_message
        else:
            # Fallback to aggregated view (backward compatibility)
            # Duplicate defects
            if insights.get("duplicates") and len(insights["duplicates"]) > 0:
                has_duplicates = True
                for group in insights["duplicates"][:10]:  # Show up to 10 duplicate groups
                    defect_ids = [group["main_defect"]["id"]]
                    if group.get("similar_defects"):
                        defect_ids.extend([d["id"] for d in group["similar_defects"]])
                    
                    defect_links = ", ".join([f"#{id}" for id in defect_ids])
                    message += f"• Defects {defect_links} are duplicates\n"
            
            # Rare/old defects
            if insights.get("rare_defects") and len(insights["rare_defects"]) > 0:
                has_rare = True
                for defect in insights["rare_defects"][:15]:  # Show up to 15 rare defects
                    age_info = defect.get("age_info", "old defect")
                    build_count = defect.get("build_count", 1)
                    defect_id = defect['id']
                    build_info = f", seen {build_count} time{'s' if build_count > 1 else ''}" if build_count > 0 else ""
                    message += f"• Defect #{defect_id} (last seen {age_info}, no recent recurrence{build_info})\n"

        # Single action notes at the end — one each, regardless of how many components had matches
        if has_duplicates:
            message += "\nℹ️ _If a defect is a duplicate, return it as a duplicate of the appropriate defect and then cancel it._\n"
        if has_rare:
            message += "ℹ️ _If a defect is invalid or hasn't occurred in a month, cancel it as unreproducible._\n"

        # If no insights at all
        if not by_component and not insights.get("duplicates") and not insights.get("rare_defects"):
            message += "• No specific insights available\n"

        # Single RTC link at the bottom for easy access to all defects
        message += "\n🔗 View defects in RTC: https://wasrtc.hursley.ibm.com:9443/jazz/web/projects/WS-CD\n"
        return message
    
    def send_data_source_unavailable_notification(self, team_name: str, components: list,
                                                  fetch_error: str, cache_issue: str,
                                                  last_updated: Optional[str] = None) -> bool:
        """Notify that defect data could not be verified, instead of sending misleading counts"""
        try:
            timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S IST')
            
            err = (fetch_error or "").lower()
            if "authentication" in err:
                cause = "Could not log in to IBM RTC (server unreachable or login/session issue)"
            elif "timeout" in err:
                cause = "IBM RTC did not respond in time"
            else:
                cause = f"Could not fetch data from IBM RTC ({fetch_error})"
            
            message = f"⚠️ Defect check could not be completed - {team_name}\n\n"
            message += "Today's defect status is unknown because the live data source is unavailable.\n\n"
            message += "What happened\n"
            message += f"• {cause}\n"
            message += "\nWhat to do\n"
            message += "• Check untriaged defects directly in RTC: https://libh-proxy1.fyre.ibm.com/cognitive/functionalAreaList.html\n"
            message += "• The monitor will retry at the next scheduled check\n"
            message += "• If this keeps happening, contact the defect monitor admin\n\n"
            if components:
                message += f"Components ({len(components)}): {', '.join(components)}\n"
            message += f"Checked at: {timestamp}"
            
            response = requests.post(self.webhook_url, json={"message": message}, timeout=10)
            response.raise_for_status()
            logger.info("✅ Data source unavailable notification sent")
            return True
        except Exception as e:
            logger.error(f"Error sending data source unavailable notification: {e}")
            return False
    
    def send_error_notification(self, error_message: str):
        """Send error notification to Slack"""
        try:
            timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S IST')
            
            message = f"🚨 Defect Monitor Error\n\n"
            message += f"An error occurred while checking for defects:\n\n"
            message += f"{error_message}\n\n"
            message += f"Time: {timestamp}"
            
            payload = {"message": message}
            
            response = requests.post(self.webhook_url, json=payload, timeout=10)
            response.raise_for_status()
            
            logger.info("✅ Error notification sent to Slack")
            
        except Exception as e:
            logger.error(f"Error sending error notification: {e}")
    
    def send_ml_training_notification(self, num_components: int, accuracy: str, total_defects: int, success: bool = True, previous_accuracy: str = None, improvement: str = None, skipped: bool = False) -> bool:
        """
        Send ML training completion notification to Slack
        
        Args:
            num_components: Number of components trained
            accuracy: Training accuracy (e.g., "56.25%")
            total_defects: Total number of defects used for training
            success: Whether training was successful
            previous_accuracy: Previous model accuracy (if exists)
            improvement: Accuracy improvement (e.g., "+5.2%")
            skipped: Whether training was skipped due to no improvement
        """
        try:
            if skipped:
                message_text = (f"🤖 *ML Model Training Skipped*\n"
                               f"• New Model Accuracy: {accuracy}\n"
                               f"• Previous Model Accuracy: {previous_accuracy}\n"
                               f"• Reason: New model not better than previous\n"
                               f"• Status: ⏭️ Keeping previous model")
            elif success:
                if previous_accuracy and improvement:
                    message_text = (f"🤖 *ML Model Training Complete for {num_components} components*\n"
                                   f"• New Accuracy: {accuracy}\n"
                                   f"• Previous Accuracy: {previous_accuracy}\n"
                                   f"• Improvement: {improvement}\n"
                                   f"• Training Defects: {total_defects}\n"
                                   f"• Status: ✅ Model Updated")
                else:
                    message_text = (f"🤖 *ML Model Training Complete for {num_components} components*\n"
                                   f"• Accuracy: {accuracy}\n"
                                   f"• Training Defects: {total_defects}\n"
                                   f"• Status: ✅ New Model Created")
            else:
                message_text = (f"🤖 *ML Model Training Failed*\n"
                               f"• Components: {num_components}\n"
                               f"• Training Defects: {total_defects}\n"
                               f"• Status: ❌ Failed")
            
            payload = {"message": message_text}
            response = requests.post(self.webhook_url, json=payload, timeout=10)
            response.raise_for_status()
            return True
        except Exception as e:
            logger.error(f"Error sending ML training notification: {e}")
            return False
    
    def send_fetch_completion_notification(self, num_components: int, total_defects: int, total_untriaged: int,
                                           failed: int = 0) -> bool:
        """
        Send component fetch completion notification to Slack
        
        Args:
            num_components: Number of components fetched
            total_defects: Total defects across all components
            total_untriaged: Total untriaged defects
        """
        try:
            if num_components == 0 and failed > 0:
                message_text = (f"🚨 *Component Fetch Failed*\n"
                               f"• Could not fetch any of {failed} components from IBM RTC\n"
                               f"• No defect data was updated - counts are not available")
            elif failed > 0:
                message_text = (f"⚠️ *Component Fetch Partially Complete*\n"
                               f"• Fetched: {num_components} components\n"
                               f"• Failed: {failed} components (data not updated)\n"
                               f"• Total Defects (fetched only): {total_defects}\n"
                               f"• Untriaged (fetched only): {total_untriaged}")
            else:
                message_text = (f"📥 *Component Fetch Complete for {num_components} components*\n"
                               f"• Total Defects: {total_defects}\n"
                               f"• Untriaged: {total_untriaged}")
            
            payload = {"message": message_text}
            response = requests.post(self.webhook_url, json=payload, timeout=10)
            response.raise_for_status()
            return True
        except Exception as e:
            logger.error(f"Error sending fetch completion notification: {e}")
            return False
    
    def send_notification_sent_confirmation(self, num_components: int, total_untriaged: int) -> bool:
        """
        Send confirmation that notification was sent
        
        Args:
            num_components: Number of components notified
            total_untriaged: Total untriaged defects
        """
        try:
            message_text = (f"📬 *Defect Notification Sent for {num_components} components*\n"
                           f"• Total Untriaged: {total_untriaged}")
            
            payload = {"message": message_text}
            response = requests.post(self.webhook_url, json=payload, timeout=10)
            response.raise_for_status()
            return True
        except Exception as e:
            logger.error(f"Error sending notification confirmation: {e}")
            return False

# Made with Bob
