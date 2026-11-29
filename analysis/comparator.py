from typing import List, Dict
from collections import defaultdict
from models.odds import Odds, Projection, OddsComparison
import statistics
import re


MARKET_PREFERENCE = {
    'spread': 1.15,
    'spread_h1': 1.10,
    'spread_q1': 1.05,
    'total': 1.00,
    'total_h1': 0.95,
    'total_q1': 0.90,
    'moneyline': 0.70,
}


def odds_group_key(odds: Odds) -> str:
    if odds.event and odds.selection:
        return f'{odds.event.lower().strip()}_{odds.market}_{odds.selection.lower().strip()}'
    return f'{odds.player}_{odds.market}'


def find_top_value_bets(comparisons: Dict[str, OddsComparison], limit: int = 5) -> List[Odds]:
    """Return unique CrazyNinja opportunities ranked by its published EV."""
    candidates = []
    for comparison in comparisons.values():
        candidates.extend(
            odds for odds in comparison.odds_list
            if odds.source == 'CrazyNinjaOddsNCAAF' and odds.source_ev is not None
        )

    unique = {}
    for odds in candidates:
        key = (odds.event or odds.player, odds.market, odds.selection or odds.player)
        if key not in unique or odds.source_ev > unique[key].source_ev:
            unique[key] = odds

    return sorted(
        unique.values(),
        key=lambda odds: (odds.combined_value_score or odds.source_ev) * MARKET_PREFERENCE.get(odds.market, 0.85),
        reverse=True,
    )[:limit]


def events_match(first: str, second: str) -> bool:
    first_parts = [part.strip().lower() for part in first.split('@', 1)]
    second_parts = [part.strip().lower() for part in second.split('@', 1)]
    return len(first_parts) == 2 and len(second_parts) == 2 and all(
        left in right or right in left
        for left, right in zip(first_parts, second_parts)
    )


def calculate_score_edge(odds: Odds, projection: Projection) -> float:
    if not odds.selection or not projection.event:
        return 0
    if odds.market == 'spread':
        match = re.search(r'(.+?)\s+([+-]?\d+(?:\.\d+)?)$', odds.selection)
        if not match or projection.projected_spread is None:
            return 0
        team = match.group(1).lower().strip()
        line = float(match.group(2))
        away, home = [part.strip().lower() for part in projection.event.split('@', 1)]
        side = _match_side(team, away, home)
        team_margin = (
            projection.projected_spread
            if side == 'home'
            else -projection.projected_spread
            if side == 'away'
            else None
        )
        return team_margin + line if team_margin is not None else 0
    if odds.market == 'total':
        match = re.search(r'([ou])\s*([+-]?\d+(?:\.\d+)?)$', odds.selection, re.IGNORECASE)
        if not match or projection.projected_total is None:
            return 0
        line = float(match.group(2))
        return projection.projected_total - line if match.group(1).lower() == 'o' else line - projection.projected_total
    return 0


def _team_label_matches(label: str, team: str) -> bool:
    """Match Covers abbreviations such as ``PITT PITT`` to full team names."""
    label_tokens = {token for token in re.findall(r"[a-z0-9]+", label.lower()) if len(token) >= 3}
    team_words = re.findall(r"[a-z0-9]+", team.lower())
    initials = ''.join(word[0] for word in team_words)
    return any(
        token in team_words
        or any(word.startswith(token) for word in team_words)
        or token == initials
        for token in label_tokens
    )


def _match_side(label: str, away: str, home: str) -> str | None:
    """Disambiguate whether ``label`` refers to the away or home team."""
    label_norm = ' '.join(label.lower().split())
    away_norm = ' '.join(away.lower().split())
    home_norm = ' '.join(home.lower().split())
    if label_norm == away_norm:
        return 'away'
    if label_norm == home_norm:
        return 'home'

    matches_away = _team_label_matches(label, away)
    matches_home = _team_label_matches(label, home)
    if matches_away and not matches_home:
        return 'away'
    if matches_home and not matches_away:
        return 'home'
    if matches_away and matches_home:
        # Prefer the closer/shorter exact-token match when one team name is a prefix of the other
        # (e.g. "Michigan" vs "Michigan State").
        label_words = set(re.findall(r"[a-z0-9]+", label_norm))
        away_words = set(re.findall(r"[a-z0-9]+", away_norm))
        home_words = set(re.findall(r"[a-z0-9]+", home_norm))
        away_score = len(label_words & away_words) - len(away_words - label_words)
        home_score = len(label_words & home_words) - len(home_words - label_words)
        if away_score != home_score:
            return 'away' if away_score > home_score else 'home'
    return None


def detect_moneyline_upset(event: str, sides: List[Odds], projection: Projection | None) -> str | None:
    """Return the underdog side when Covers projects a moneyline upset."""
    if not event or not sides or not projection or projection.projected_spread is None or len(sides) < 2:
        return None

    away, home = [part.strip() for part in event.split('@', 1)]
    model_team = home if projection.projected_spread > 0 else away
    market_favorite = min(sides, key=lambda item: item.odds)
    market_favorite_team = market_favorite.selection if market_favorite else None
    if not market_favorite_team or _team_label_matches(market_favorite_team, model_team):
        return None

    if any(item.selection and _team_label_matches(item.selection, model_team) for item in sides):
        return model_team
    return None


def projection_recommendation(odds: Odds) -> str | None:
    """Describe the Covers score-model side supported by an odds record."""
    if not odds.event or odds.projected_spread is None:
        return None
    if odds.market == 'spread' and odds.score_edge is not None:
        if odds.score_edge <= 0:
            return None
        return f"{odds.selection} ({odds.score_edge:+.1f} pts)"
    if odds.market == 'total' and odds.score_edge is not None:
        line_match = re.search(r'([ou])\s*([+-]?\d+(?:\.\d+)?)$', odds.selection, re.IGNORECASE)
        if not line_match or odds.projected_total is None:
            return None
        line = float(line_match.group(2))
        projected_over = odds.projected_total > line
        direction = 'OVER' if projected_over else 'UNDER'
        if line_match.group(1).lower() == 'u':
            direction = 'UNDER' if not projected_over else 'OVER'
        return f"{direction} {odds.line} ({abs(odds.score_edge):.1f} pts)"
    if odds.market == 'moneyline':
        away, home = [part.strip() for part in odds.event.split('@', 1)]
        model_team = home if odds.projected_spread > 0 else away
        # The Covers line scraper does not expose a moneyline favorite
        # independently; only report a model side, not a fabricated ML edge.
        if odds.selection and _team_label_matches(odds.selection, model_team):
            return f"Model side: {model_team}"
    return None


def attach_score_value(odds: Odds, projections: List[Projection]) -> None:
    if not odds.event:
        return
    for projection in projections:
        if projection.event and events_match(odds.event, projection.event):
            odds.projected_spread = projection.projected_spread
            odds.projected_total = projection.projected_total
            odds.score_edge = calculate_score_edge(odds, projection)
            odds.score_support = min(max(odds.score_edge, 0) * 10, 100)
            return

def calculate_ev(odds: Odds, projection: Projection = None) -> float:
    """
    Calculate expected value. Simplified: EV = (implied_prob * (odds - 1)) - (1 - implied_prob)
    But for positive EV bets.
    """
    implied_prob = 1 / odds.odds
    if projection:
        true_prob = projection.projection / 100  # assume projection is percentage
        ev = (true_prob * (odds.odds - 1)) - ((1 - true_prob) * 1)
    else:
        ev = 0  # no projection
    odds.ev = ev
    return ev

def group_odds_by_player_market(odds_list: List[Odds], projections: List[Projection]) -> Dict[str, OddsComparison]:
    """
    Group odds and projections by player and market
    """
    comparisons = defaultdict(lambda: OddsComparison(player='', market='', odds_list=[], projections=[]))
    
    for odds in odds_list:
        key = odds_group_key(odds)
        if not comparisons[key].player:
            comparisons[key].player = odds.player
            comparisons[key].market = odds.market
        comparisons[key].odds_list.append(odds)
    
    for proj in projections:
        key = f"{proj.player}_{proj.market}"
        comparisons[key].projections.append(proj)
    
    return dict(comparisons)

def find_best_odds(comparison: OddsComparison) -> Odds:
    """
    Find the odds with highest decimal (best payout)
    """
    if not comparison.odds_list:
        return None
    return max(comparison.odds_list, key=lambda o: o.odds)


def select_moneyline_underdogs(
    comparisons: Dict[str, OddsComparison],
    projections: List[Projection],
    max_projected_deficit: float = 3.0,
) -> List[OddsComparison]:
    """Keep market underdogs projected to win or finish within the allowed deficit."""
    events: dict[str, list[tuple[OddsComparison, float, str]]] = defaultdict(list)
    for comparison in comparisons.values():
        if comparison.market != "moneyline" or not comparison.odds_list:
            continue
        first_odds = comparison.odds_list[0]
        if not first_odds.event or not first_odds.selection:
            continue
        median_odds = statistics.median(odds.odds for odds in comparison.odds_list)
        events[first_odds.event.casefold().strip()].append(
            (comparison, median_odds, first_odds.selection)
        )

    underdogs = []
    for event_sides in events.values():
        sides = [(comparison, price) for comparison, price, _ in event_sides]
        if len(sides) != 2 or sides[0][1] == sides[1][1]:
            continue
        underdog_index = max(range(2), key=lambda index: sides[index][1])
        underdog, _ = sides[underdog_index]
        dog_selection = event_sides[underdog_index][2]
        favorite_selection = event_sides[1 - underdog_index][2]
        event = underdog.odds_list[0].event
        if not event:
            continue
        projection = next(
            (
                item for item in projections
                if item.event and events_match(event, item.event)
            ),
            None,
        )
        if (
            not projection
            or projection.away_score is None
            or projection.home_score is None
        ):
            continue

        away, home = [part.strip() for part in event.split("@", 1)]
        if _team_label_matches(dog_selection, away):
            dog_score = projection.away_score
        elif _team_label_matches(dog_selection, home):
            dog_score = projection.home_score
        else:
            continue

        if _team_label_matches(favorite_selection, away):
            favorite_score = projection.away_score
        elif _team_label_matches(favorite_selection, home):
            favorite_score = projection.home_score
        else:
            continue

        if dog_score >= favorite_score - max_projected_deficit:
            underdogs.append(underdog)
    return underdogs


def calculate_blended_score(comparison: OddsComparison) -> float:
    """
    Blended score: average odds weighted by book reliability or simple average
    """
    if not comparison.odds_list:
        return 0
    odds_values = [o.odds for o in comparison.odds_list]
    return statistics.mean(odds_values)


def calculate_market_difference(comparison: OddsComparison) -> float:
    """Measure the best price against the market median as a percentage."""
    if not comparison.odds_list:
        return 0
    prices = [odds.odds for odds in comparison.odds_list]
    reference = statistics.median(prices)
    best = max(prices)
    comparison.reference_odds = reference
    return ((best - reference) / reference) * 100 if reference else 0

def analyze_comparisons(comparisons: Dict[str, OddsComparison]) -> Dict[str, OddsComparison]:
    """
    Analyze each comparison: calculate EVs or % diff from sharp, find best, blended score
    """
    sharp_bookmakers = {'pinnacle', 'circa'}
    projections = [projection for comparison in comparisons.values() for projection in comparison.projections]
    
    for key, comp in comparisons.items():
        # Find sharp odds (highest from Pinnacle or Circa, or fallback to best odds)
        sharp_odds = None
        for odds in comp.odds_list:
            if any(sb in odds.bookmaker.lower() for sb in sharp_bookmakers):
                if sharp_odds is None or odds.odds > sharp_odds:
                    sharp_odds = odds.odds
        
        # If no sharp bookmaker, use the best odds as reference
        if sharp_odds is None:
            sharp_odds = max((o.odds for o in comp.odds_list), default=None)
        
        # Calculate % diff from sharp for each odds
        for odds in comp.odds_list:
            if sharp_odds is not None:
                odds.ev = ((odds.odds - sharp_odds) / sharp_odds) * 100
            else:
                odds.ev = None
            attach_score_value(odds, projections)
        
        comp.best_odds = find_best_odds(comp)
        comp.blended_score = calculate_blended_score(comp)
        comp.market_difference = calculate_market_difference(comp)
        cno_values = [o.source_ev for o in comp.odds_list if o.source_ev is not None]
        best_cno = max((o for o in comp.odds_list if o.source_ev is not None), key=lambda o: o.source_ev, default=None)
        if best_cno:
            best_cno.combined_value_score = (
                (best_cno.source_ev * 0.5)
                + ((best_cno.score_support or 0) * 0.3)
                + (comp.market_difference * 0.2)
            )
            comp.value_score = best_cno.combined_value_score * MARKET_PREFERENCE.get(best_cno.market, 0.85)
        else:
            comp.value_score = comp.market_difference * MARKET_PREFERENCE.get(comp.market, 0.85)
    
    return comparisons