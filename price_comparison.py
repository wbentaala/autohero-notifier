#!/usr/bin/env python3
"""Price comparison with Argus and LaCentrale"""

import re
import logging
from typing import Dict, Optional, List
from dataclasses import dataclass
from playwright.sync_api import sync_playwright

logger = logging.getLogger(__name__)


@dataclass
class MarketPrice:
    source: str  # 'argus', 'lacentrale'
    price: float
    url: str
    confidence: float  # 0-1, how confident we are in the match


class PriceComparator:
    """Compare Autohero prices with market prices from Argus/LaCentrale"""
    
    def __init__(self, config: Dict):
        self.config = config
        self.enabled = config.get('price_comparison', {}).get('enabled', True)
        self.sources = config.get('price_comparison', {}).get('sources', ['argus', 'lacentrale'])
        self.max_premium_pct = config.get('price_comparison', {}).get('max_market_premium_pct', 10)
        self.good_deal_threshold = config.get('price_comparison', {}).get('good_deal_threshold_pct', -5)
        
        # Cache pour éviter de re-scraper
        self._price_cache = {}
    
    def _normalize_model(self, make: str, model: str, version: str) -> str:
        """Normalise le modèle pour recherche"""
        # Nettoie la version (enlève finition, moteur, etc.)
        clean = f"{make} {model}".lower().strip()
        # Enlève caractères spéciaux
        clean = re.sub(r'[^\w\s-]', '', clean)
        clean = re.sub(r'\s+', '-', clean)
        return clean
    
    def _make_search_query(self, car: 'Car') -> str:
        """Génère la requête de recherche pour Argus/LaCentrale"""
        return self._normalize_model(car.make, car.model, car.version)
    
    def get_market_prices(self, car: 'Car') -> List[MarketPrice]:
        """Récupère les prix de marché depuis Argus et LaCentrale"""
        if not self.enabled:
            return []
        
        cache_key = f"{car.make}_{car.model}_{car.version}_{car.year}"
        if cache_key in self._price_cache:
            return self._price_cache[cache_key]
        
        prices = []
        query = self._make_search_query(car)
        
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=['--no-sandbox', '--disable-dev-shm-usage'])
            context = browser.new_context(
                viewport={'width': 1920, 'height': 1080},
                user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
                locale='fr-FR'
            )
            page = context.new_page()
            
            try:
                if 'argus' in self.sources:
                    price = self._scrape_argus(page, car, query)
                    if price:
                        prices.append(price)
                
                if 'lacentrale' in self.sources:
                    price = self._scrape_lacentrale(page, car, query)
                    if price:
                        prices.append(price)
                        
            except Exception as e:
                logger.debug(f"Erreur comparaison prix: {e}")
            finally:
                browser.close()
        
        self._price_cache[cache_key] = prices
        return prices
    
    def _scrape_argus(self, page, car: 'Car', query: str) -> Optional[MarketPrice]:
        """Scrape le prix Argus"""
        try:
            url = f"https://www.largus.fr/occasion/auto/--modele--{query}.htm"
            page.goto(url, wait_until='domcontentloaded', timeout=30000)
            page.wait_for_timeout(2000)
            
            # Cherche le prix Argus (sélecteurs à adapter selon le site)
            price_selectors = [
                '[data-testid="price-argus"]',
                '.price-argus',
                '.cotation-value',
                '[itemprop="price"]'
            ]
            
            for sel in price_selectors:
                try:
                    el = page.locator(sel).first
                    if el.count() > 0 and el.is_visible():
                        text = el.inner_text()
                        price = self._extract_price(text)
                        if price:
                            return MarketPrice('argus', price, url, 0.8)
                except:
                    continue
        except Exception as e:
            logger.debug(f"Argus scrape error: {e}")
        return None
    
    def _scrape_lacentrale(self, page, car: 'Car', query: str) -> Optional[MarketPrice]:
        """Scrape le prix LaCentrale"""
        try:
            url = f"https://www.lacentrale.fr/cote-auto-{query}.html"
            page.goto(url, wait_until='domcontentloaded', timeout=30000)
            page.wait_for_timeout(2000)
            
            price_selectors = [
                '.cotation-price',
                '.price-value',
                '[data-testid="price"]',
                '.js-cotation-price'
            ]
            
            for sel in price_selectors:
                try:
                    el = page.locator(sel).first
                    if el.count() > 0 and el.is_visible():
                        text = el.inner_text()
                        price = self._extract_price(text)
                        if price:
                            return MarketPrice('lacentrale', price, url, 0.8)
                except:
                    continue
        except Exception as e:
            logger.debug(f"LaCentrale scrape error: {e}")
        return None
    
    def _extract_price(self, text: str) -> Optional[float]:
        """Extrait un prix depuis du texte"""
        # Cherche patterns: 15 000 €, 15000€, 15 000EUR, etc.
        patterns = [
            r'(\d{1,3}(?:[ \u202f.,]\d{3})*)\s*€',
            r'(\d{1,3}(?:[ \u202f.,]\d{3})*)\s*EUR',
            r'(\d{5,6})'
        ]
        for pattern in patterns:
            matches = re.findall(pattern, text, re.IGNORECASE)
            for m in matches:
                try:
                    val = int(m.replace(' ', '').replace('\u202f', '').replace(',', '').replace('.', ''))
                    if 1000 <= val <= 500000:
                        return float(val)
                except:
                    continue
        return None
    
    def analyze_price(self, autohero_price: float, market_prices: List[MarketPrice]) -> Dict:
        """Analyse le prix Autohero vs marché"""
        if not market_prices:
            return {
                'status': 'unknown',
                'message': 'Pas de prix marché disponible',
                'premium_pct': 0,
                'market_price': None
            }
        
        # Prix marché moyen (pondéré par confiance)
        total_weight = sum(p.confidence for p in market_prices)
        if total_weight == 0:
            market_price = sum(p.price for p in market_prices) / len(market_prices)
        else:
            market_price = sum(p.price * p.confidence for p in market_prices) / total_weight
        
        premium_pct = ((autohero_price - market_price) / market_price) * 100
        
        if premium_pct <= self.good_deal_threshold:
            status = 'good_deal'
            message = f"🟢 Bonne affaire ! {-premium_pct:.1f}% sous le marché"
        elif premium_pct <= self.max_premium_pct:
            status = 'fair'
            message = f"🟡 Prix correct ({premium_pct:+.1f}% vs marché)"
        else:
            status = 'overpriced'
            message = f"🔴 Surpayé de {premium_pct:.1f}% vs marché"
        
        return {
            'status': status,
            'message': message,
            'premium_pct': round(premium_pct, 1),
            'market_price': round(market_price),
            'sources': [f"{p.source}: {p.price:,.0f}€" for p in market_prices]
        }
    
    def format_comparison_message(self, car: 'Car', analysis: Dict) -> str:
        """Formate le message de comparaison pour Telegram"""
        lines = []
        
        status_emoji = {
            'good_deal': '🟢',
            'fair': '🟡', 
            'overpriced': '🔴',
            'unknown': '⚪'
        }
        
        emoji = status_emoji.get(analysis['status'], '⚪')
        
        lines.append(f"{emoji} **Comparaison Prix Marché**")
        lines.append("")
        lines.append(f"💰 Autohero: **{car.price:,.0f} €**")
        
        if analysis['market_price']:
            lines.append(f"📊 Prix marché: **{analysis['market_price']:,.0f} €**")
            lines.append(f"📈 Écart: **{analysis['premium_pct']:+.1f}%**")
        
        if analysis.get('sources'):
            lines.append("")
            lines.append("📊 **Sources:**")
            for src in analysis['sources']:
                lines.append(f"  • {src}")
        
        lines.append("")
        lines.append(f"{analysis['message']}")
        
        return "\n".join(lines)


# Pour compatibilité avec l'existant
def get_market_prices(car: 'Car', config: Dict) -> List[MarketPrice]:
    """Point d'entrée simple"""
    comparator = PriceComparator(config)
    return comparator.get_market_prices(car)


def analyze_price(autohero_price: float, market_prices: List[MarketPrice], config: Dict) -> Dict:
    comparator = PriceComparator(config)
    return comparator.analyze_price(autohero_price, market_prices)