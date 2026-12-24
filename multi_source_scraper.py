#!/usr/bin/env python3
"""Multi-source car scraper: Autohero + LaCentrale + Argus"""

import os
import sys
import json
import time
import logging
import re
from datetime import datetime
from typing import List, Dict, Optional, Any
from dataclasses import dataclass, asdict
from pathlib import Path

import yaml
import requests
from playwright.sync_api import sync_playwright

from price_comparison import PriceComparator

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)


@dataclass
class Car:
    id: str
    source: str  # 'autohero', 'lacentrale', 'argus'
    make: str
    model: str
    version: str
    year: int
    mileage: int
    price: float
    fuel_type: str
    transmission: str
    location: str
    url: str
    images: List[str]
    first_seen: str
    price_history: List[Dict]
    previous_owners: int = 0
    ctl_date: Optional[str] = None

    @property
    def key(self) -> str:
        version_clean = self.version.replace(' ', '_').replace('/', '_')[:30]
        return f"{self.source}_{self.make}_{self.model}_{version_clean}_{self.year}_{self.mileage}_{self.price}"

    @property
    def full_name(self) -> str:
        return f"{self.make} {self.model} {self.version}".strip()

    def matches_filters(self, filters: Dict) -> bool:
        if self.price > filters.get('max_price', float('inf')):
            return False
        max_mileage = filters.get('max_mileage', float('inf'))
        if max_mileage != float('inf'):
            if self.mileage <= 0 or self.mileage > max_mileage:
                return False
        if self.year > 0 and self.year < filters.get('min_year', 0):
            return False

        models = filters.get('models', [])
        if models and not any(m.lower() in self.full_name.lower() for m in models):
            return False

        body_types = filters.get('body_types', [])
        if body_types:
            detected_body = self._detect_body_type()
            if detected_body not in body_types:
                return False

        fuel_types = filters.get('fuel_types', [])
        if fuel_types and self.fuel_type not in fuel_types:
            return False

        transmissions = filters.get('transmissions', [])
        if transmissions and self.transmission not in transmissions:
            return False

        max_owners = filters.get('max_previous_owners')
        if max_owners is not None:
            if self.previous_owners <= 0 or self.previous_owners > max_owners:
                return False

        # Exclude keywords
        exclude_keywords = filters.get('exclude_keywords', [])
        if exclude_keywords:
            text = (self.full_name + " " + self.version).lower()
            if any(kw.lower() in text for kw in exclude_keywords):
                return False

        # Price per km check
        max_price_per_km = filters.get('max_price_per_km')
        if max_price_per_km and self.mileage > 0:
            price_per_km = self.price / self.mileage
            if price_per_km > max_price_per_km:
                return False

        return True

    def _detect_body_type(self) -> str:
        text = (self.full_name + " " + self.version).lower()
        suv_keywords = [
            'suv', 'crossover', 'crossland', 'grandland', 'x1', 'x3', 'x5', 'x7',
            'q3', 'q5', 'q7', 'q8', 'gla', 'glb', 'glc', 'gle', 'gls',
            'nx', 'ux', 'rx', 'lx', 'cx-3', 'cx-30', 'cx-5', 'cx-60', 'cx-80',
            'tucson', 'sportage', 'kona', 'korando', 'xceed', 'niro', 'yaris cross',
            'c-hr', 'rav4', 'highlander', 'cr-v', 'hr-v', 'zr-v', 'e-cross',
            'qashqai', 'x-trail', 'juke', 'kicks', 'captur', 'kadjar', 'koleos', 'arkana', 'symbioz',
            '2008', '3008', '5008', 'e-2008', 'e-3008', 't-cross', 't-roc', 'tiguan',
            'macan', 'cayenne', 'stonic', 'bayon', 'venue', 'creta', 'santa fe',
            'touareg', 'tiguan', 't-cross', 't-roc', 'taos', 'teramont',
            'kodiak', 'karoc', 'kamiq', 'enkla', 'elroq',
            'ecosport', 'puma', 'kuga', 'edge', 'explorer', 'mach-e',
            'cx-3', 'cx-30', 'cx-5', 'cx-50', 'cx-60', 'cx-70', 'cx-80', 'cx-90',
            'korando', 'aktio', 'rexton', 'tivoli', 'xev',
            'urban cruiser', 'bz4x', 'rav4', 'highlander', 'c-hr', 'yaris cross',
            'ix3', 'ix1', 'ix', 'iX', 'iX1', 'iX3', 'iX5',
            'eqa', 'eqb', 'eqc', 'eqe', 'eqs', 'gla', 'glb', 'glc', 'gle', 'gls',
            'e-tron', 'q2', 'q3', 'q4', 'q5', 'q7', 'q8',
            'models', 'model x', 'model y',
            'sorento', 'selto', 'seltos',
            'tucson', 'kona', 'sportage', 'niro',
            'x-trail', 'qashqai', 'juke', 'ariya',
            '500x', 'tonale', 'junior',
            'grecale', 'levante',
        ]
        suv_keywords = list(set(kw.lower() for kw in suv_keywords))
        if any(kw in text for kw in suv_keywords):
            return 'SUV'
        return 'Autre'

    def get_drop_percentage(self) -> float:
        if len(self.price_history) < 2:
            return 0.0
        old_price = self.price_history[-2]['price']
        new_price = self.price_history[-1]['price']
        if old_price <= 0:
            return 0.0
        return ((old_price - new_price) / old_price) * 100


class MultiSourceScraper:
    """Scraper multi-sources: Autohero + LaCentrale + Argus"""

    def __init__(self, config: Dict):
        self.config = config
        self.filters = config['filters']
        self.enabled_sources = config.get('sources', ['autohero', 'lacentrale', 'argus'])
        self.country = config.get('autohero', {}).get('country', 'fr')
        self.max_pages = config.get('autohero', {}).get('max_pages', 1)
        self.request_delay = config.get('autohero', {}).get('request_delay', 2)

        self.seen_cars_file = Path('seen_cars.json')
        self.seen_cars = self._load_seen_cars()

    def _load_seen_cars(self) -> Dict:
        if self.seen_cars_file.exists():
            try:
                with open(self.seen_cars_file, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception as e:
                logger.warning(f"Impossible de charger seen_cars.json: {e}")
        return {}

    def _save_seen_cars(self):
        try:
            with open(self.seen_cars_file, 'w', encoding='utf-8') as f:
                json.dump(self.seen_cars, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error(f"Impossible de sauvegarder seen_cars.json: {e}")

    def scrape(self) -> List[Car]:
        all_cars = []

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=['--no-sandbox', '--disable-dev-shm-usage'])
            context = browser.new_context(
                viewport={'width': 1920, 'height': 1080},
                user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
                locale='fr-FR'
            )
            page = context.new_page()

            try:
                if 'autohero' in self.enabled_sources:
                    logger.info("=== Scraping Autohero ===")
                    cars = self._scrape_autohero(page)
                    all_cars.extend(cars)

                if 'lacentrale' in self.enabled_sources:
                    logger.info("=== Scraping LaCentrale ===")
                    cars = self._scrape_lacentrale(page)
                    all_cars.extend(cars)

                if 'argus' in self.enabled_sources:
                    logger.info("=== Scraping Argus ===")
                    cars = self._scrape_argus(page)
                    all_cars.extend(cars)

            except Exception as e:
                logger.error(f"Erreur scraping: {e}")
            finally:
                browser.close()

        # Filtrer et dédupliquer
        filtered_cars = [c for c in all_cars if c.matches_filters(self.filters)]
        unique_cars = self._deduplicate(filtered_cars)
        return unique_cars

    def _deduplicate(self, cars: List[Car]) -> List[Car]:
        """Déduplique par clé unique"""
        seen = {}
        for car in cars:
            if car.key not in seen:
                seen[car.key] = car
        return list(seen.values())

    def _build_autohero_url(self, make: str = None) -> str:
        params = []
        if self.filters.get('max_price'):
            params.append(f"maxPrice={self.filters['max_price']}")
        if self.filters.get('max_mileage'):
            params.append(f"maxMileage={self.filters['max_mileage']}")
        if self.filters.get('min_year'):
            params.append(f"minYear={self.filters['min_year']}")
        if make:
            params.append(f"brand={make}")
        params.append("sort=createdAt:desc")
        query = "&".join(params)
        return f"https://www.autohero.com/fr/search?{query}"

    def _scrape_autohero(self, page) -> List[Car]:
        all_cars = []
        models = self.filters.get('models', [])

        if models:
            for make in models:
                logger.info(f"=== Autohero - Recherche marque: {make} ===")
                search_url = self._build_autohero_url(make=make)
                cars = self._scrape_autohero_pages(page, make)
                all_cars.extend(cars)
        else:
            search_url = self._build_autohero_url()
            cars = self._scrape_autohero_pages(page, None)
            all_cars.extend(cars)
        return all_cars

    def _scrape_autohero_pages(self, page, make: str) -> List[Car]:
        all_cars = []
        search_url = self._build_autohero_url(make)
        logger.info(f"Navigation vers: {search_url}")
        page.goto(search_url, wait_until='domcontentloaded', timeout=60000)
        page.wait_for_timeout(8000)

        for page_num in range(1, self.max_pages + 1):
            logger.info(f"  Page {page_num}...")
            cars = self._extract_autohero_cars(page)
            logger.info(f"    Trouvé {len(cars)} voitures")
            all_cars.extend(cars)

            if page_num < self.max_pages:
                if not self._go_to_next_page(page):
                    break
                page.wait_for_timeout(3000)
        return all_cars

    def _extract_autohero_cars(self, page) -> List[Car]:
        cars = []
        html = page.content()
        pattern = r'<script type="application/ld\+json">(.*?)</script>'
        import re
        matches = re.findall(pattern, html, re.DOTALL)
        for match in matches:
            try:
                data = json.loads(match.strip())
                products = data if isinstance(data, list) else [data]
                for product in products:
                    if product.get('@type') == 'Product' or product.get('@type', '').endswith('Product'):
                        car = self._parse_autohero_product(product)
                        if car:
                            car.source = 'autohero'
                            cars.append(car)
            except:
                pass
        return cars

    def _parse_autohero_product(self, product: Dict) -> Optional[Car]:
        try:
            car_id = product.get('productID', '')
            url = product.get('url', '')
            if not car_id and url:
                car_id = url.split('/')[-1].split('-')[-1] if '/id/' in url else url.split('/')[-1]
            if not car_id:
                return None

            make = product.get('brand', '')
            if isinstance(make, dict):
                make = make.get('name', '')

            name = product.get('name', '')
            version = product.get('description', '')
            model = name
            if make and name.startswith(make):
                model = name[len(make):].strip()

            price = 0
            offers = product.get('offers', [])
            if offers:
                offer = offers[0] if isinstance(offers, list) else offers
                price = float(offer.get('price', 0))
            if price == 0:
                return None

            images = []
            image = product.get('image', '')
            if isinstance(image, list):
                images = image[:3]
            elif image:
                images = [image]

            fixed_images = []
            for img in images:
                if '{size}' in img:
                    for size in ['768x432', '640x360', '1200x675']:
                        fixed_images.append(img.replace('{size}', size))
                else:
                    fixed_images.append(img)
            images = fixed_images[:3]

            year = self._extract_year(version)
            mileage = 0
            fuel_type = self._extract_fuel_type(version)
            transmission = self._extract_transmission(version)
            location = ''

            return Car(
                id=car_id,
                source='autohero',
                make=make,
                model=model,
                version=version,
                year=year,
                mileage=mileage,
                price=price,
                fuel_type=fuel_type,
                transmission=transmission,
                location=location,
                url=url if url.startswith('http') else f"https://www.autohero.com{url}",
                images=images,
                first_seen=datetime.now().isoformat(),
                price_history=[{'price': price, 'date': datetime.now().isoformat()}],
                previous_owners=0
            )
        except Exception as e:
            logger.debug(f"Erreur parse product: {e}")
            return None

    def _scrape_lacentrale(self, page) -> List[Car]:
        """Scrape LaCentrale - liste voitures occasion"""
        cars = []
        logger.info("=== Scraping LaCentrale ===")
        
        # Construire l'URL de recherche LaCentrale
        base_url = "https://www.lacentrale.fr/listing"
        params = []
        if self.filters.get('max_price'):
            params.append(f"budgetMax={self.filters['max_price']}")
        if self.filters.get('max_mileage'):
            params.append(f"kmMax={self.filters['max_mileage']}")
        if self.filters.get('min_year'):
            params.append(f"yearMin={self.filters['min_year']}")
        
        # Types de carburant
        fuel_map = {'Petrol': 'ESSENCE', 'Diesel': 'DIESEL', 'Hybrid': 'HYBRIDE', 'Electric': 'ELECTRIQUE', 'Plug-in Hybrid': 'HYBRIDE_RECHARGEABLE'}
        fuel_types = self.filters.get('fuel_types', [])
        if fuel_types:
            energies = [fuel_map.get(f, f) for f in fuel_types]
            params.append(f"energies={','.join(energies)}")
        
        # Types de carrosserie
        body_map = {'SUV': 'SUV', 'Berline': 'BERLINE', 'Break': 'BREAK', 'Compacte': 'COMPACTE', 'Citadine': 'CITADINE'}
        body_types = self.filters.get('body_types', [])
        if body_types:
            carrosseries = [body_map.get(b, b) for b in body_types]
            params.append(f"bodyTypes={','.join(carrosseries)}")
        
        # Marques
        models = self.filters.get('models', [])
        if models:
            makes = [m.split()[0] for m in models]  # Prend la marque (premier mot)
            params.append(f"makes={','.join(makes)}")
        
        params.append("sortBy=relevance")
        params.append("page=1")
        
        query = "&".join(params)
        search_url = f"https://www.lacentrale.fr/listing?{query}"
        
        logger.info(f"Navigation LaCentrale: {search_url}")
        
        try:
            page.goto(search_url, wait_until='domcontentloaded', timeout=60000)
            page.wait_for_timeout(5000)
            
            for page_num in range(1, self.max_pages + 1):
                logger.info(f"  Page {page_num}...")
                
                # Extraire les voitures de la page
                cars = self._extract_lacentrale_cars(page)
                logger.info(f"  Trouvé {len(cars)} voitures")
                
                # Page suivante
                if not self._go_to_next_page_lacentrale(page):
                    break
                page.wait_for_timeout(3000)
                
        except Exception as e:
            logger.error(f"Erreur LaCentrale: {e}")
        
        return cars

    def _extract_lacentrale_cars(self, page) -> List[Car]:
        cars = []
        try:
            # LaCentrale utilise des cartes de véhicules
            car_elements = page.locator('.listing-item, .vehicle-card, .ad-card, [data-testid="vehicle-card"]').all()
            
            for elem in car_elements:
                try:
                    # Extraire les infos de base
                    title_elem = elem.locator('.title, .vehicle-title, h3, .ad-title').first
                    price_elem = elem.locator('.price, .price-value, .price__value').first
                    mileage_elem = elem.locator('.mileage, .km, .odometer').first
                    year_elem = elem.locator('.year, .annee, .registration-year').first
                    link_elem = elem.locator('a').first
                    
                    title = title_elem.inner_text().strip() if title_elem.count() > 0 else ''
                    price_text = price_elem.inner_text().strip() if price_elem.count() > 0 else ''
                    mileage_text = mileage_elem.inner_text().strip() if mileage_elem.count() > 0 else ''
                    year_text = year_elem.inner_text().strip() if year_elem.count() > 0 else ''
                    url = link_elem.get_attribute('href') if link_elem.count() > 0 else ''
                    
                    if not title or not price_text:
                        continue
                    
                    # Parser le titre
                    parts = title.split(' ')
                    make = parts[0] if parts else ''
                    model = ' '.join(parts[1:2]) if len(parts) > 1 else ''
                    version = ' '.join(parts[2:]) if len(parts) > 2 else ''
                    
                    # Parser prix
                    price = self._extract_price(price_text)
                    if not price or price == 0:
                        continue
                    
                    # Parser kilométrage
                    mileage = self._parse_mileage(mileage_text)
                    
                    # Parser année
                    year = self._extract_year_from_text(year_text) or self._extract_year_from_text(title)
                    
                    # Images
                    img_elem = page.locator('img').first
                    images = []
                    try:
                        img_src = img_elem.get_attribute('src') or img_elem.get_attribute('data-src')
                        if img_src:
                            images = [img_src]
                    except:
                        pass
                    
                    car = Car(
                        id=f"lc_{hash(title + str(price))}",
                        source='lacentrale',
                        make=make,
                        model=model,
                        version=version,
                        year=year,
                        mileage=mileage,
                        price=price,
                        fuel_type='',  # À extraire si possible
                        transmission='',
                        location='',
                        url=f"https://www.lacentrale.fr{url}" if url and not url.startswith('http') else url,
                        images=images,
                        first_seen=datetime.now().isoformat(),
                        price_history=[{'price': price, 'date': datetime.now().isoformat()}],
                        previous_owners=0
                    )
                    cars.append(car)
                    
                except Exception as e:
                    logger.debug(f"Erreur extraction LaCentrale: {e}")
                    continue
                    
        except Exception as e:
            logger.debug(f"Erreur extraction LaCentrale: {e}")
        
        return cars

    def _go_to_next_page_lacentrale(self, page) -> bool:
        try:
            page.wait_for_timeout(2000)
            next_selectors = [
                'a:has-text("Suivant")',
                'button:has-text("Suivant")',
                'a[aria-label="Page suivante"]',
                '.pagination a:has-text("›")',
                '.pagination a:has-text("»")',
                '.pagination .next a',
                '.pagination .next',
                '[data-testid="pagination-next"]',
            ]
            for sel in next_selectors:
                try:
                    btn = page.locator(sel).first
                    if btn.count() > 0 and btn.is_visible(timeout=1000):
                        if not btn.is_disabled():
                            btn.click()
                            page.wait_for_timeout(3000)
                            return True
                except:
                    continue
            return False
        except Exception as e:
            logger.debug(f"Pas de page suivante LaCentrale: {e}")
            return False

    def _scrape_argus(self, page) -> List[Car]:
        """Scrape Argus - liste voitures occasion"""
        cars = []
        logger.info("=== Scraping Argus ===")
        
        # Construire l'URL de recherche Argus
        base_url = "https://www.largus.fr/occasion"
        params = []
        if self.filters.get('max_price'):
            params.append(f"budgetMax={self.filters['max_price']}")
        if self.filters.get('max_mileage'):
            params.append(f"kmMax={self.filters['max_mileage']}")
        if self.filters.get('min_year'):
            params.append(f"yearMin={self.filters['min_year']}")
        
        fuel_map = {'Petrol': 'ESSENCE', 'Diesel': 'DIESEL', 'Hybrid': 'HYBRIDE', 'Electric': 'ELECTRIQUE', 'Plug-in Hybrid': 'HYBRIDE_RECHARGEABLE'}
        fuel_types = self.filters.get('fuel_types', [])
        if fuel_types:
            energies = [fuel_map.get(f, f) for f in fuel_types]
            params.append(f"energies={','.join(energies)}")
        
        models = self.filters.get('models', [])
        if models:
            makes = [m.split()[0] for m in models]
            params.append(f"makes={','.join(makes)}")
        
        params.append("page=1")
        params.append("sort=relevance")
        
        query = "&".join(params)
        search_url = f"{base_url}?{query}"
        
        logger.info(f"Navigation Argus: {search_url}")
        
        try:
            page.goto(search_url, wait_until='domcontentloaded', timeout=60000)
            page.wait_for_timeout(5000)
            
            for page_num in range(1, self.max_pages + 1):
                logger.info(f"  Page {page_num}...")
                
                cars = self._extract_argus_cars(page)
                logger.info(f"  Trouvé {len(cars)} voitures")
                
                if not self._go_to_next_page_argus(page):
                    break
                page.wait_for_timeout(3000)
                
        except Exception as e:
            logger.error(f"Erreur Argus: {e}")
        
        return cars

    def _extract_argus_cars(self, page) -> List[Car]:
        cars = []
        try:
            # Argus utilise des cartes de véhicules
            car_elements = page.locator('.vehicle-card, .ad-card, .listing-item, .car-card').all()
            
            for elem in car_elements:
                try:
                    title_elem = elem.locator('.title, .vehicle-title, h3, .ad-title').first
                    price_elem = elem.locator('.price, .price-value, .price__value').first
                    mileage_elem = elem.locator('.mileage, .km, .odometer').first
                    year_elem = elem.locator('.year, .annee, .registration-year').first
                    link_elem = elem.locator('a').first
                    
                    title = title_elem.inner_text().strip() if title_elem.count() > 0 else ''
                    price_text = price_elem.inner_text().strip() if price_elem.count() > 0 else ''
                    mileage_text = mileage_elem.inner_text().strip() if mileage_elem.count() > 0 else ''
                    year_text = year_elem.inner_text().strip() if year_elem.count() > 0 else ''
                    url = link_elem.get_attribute('href') if link_elem.count() > 0 else ''
                    
                    if not title or not price_text:
                        continue
                    
                    parts = title.split(' ')
                    make = parts[0] if parts else ''
                    model = ' '.join(parts[1:2]) if len(parts) > 1 else ''
                    version = ' '.join(parts[2:]) if len(parts) > 2 else ''
                    
                    price = self._extract_price(price_text)
                    if not price or price == 0:
                        continue
                    
                    mileage = self._parse_mileage(mileage_text)
                    year = self._extract_year_from_text(year_text) or self._extract_year_from_text(title)
                    
                    img_elem = page.locator('img').first
                    images = []
                    try:
                        img_src = img_elem.get_attribute('src') or img_elem.get_attribute('data-src')
                        if img_src:
                            images = [img_src]
                    except:
                        pass
                    
                    car = Car(
                        id=f"argus_{hash(title + str(price))}",
                        source='argus',
                        make=make,
                        model=model,
                        version=version,
                        year=year,
                        mileage=mileage,
                        price=price,
                        fuel_type='',
                        transmission='',
                        location='',
                        url=f"https://www.largus.fr{url}" if url and not url.startswith('http') else url,
                        images=images,
                        first_seen=datetime.now().isoformat(),
                        price_history=[{'price': price, 'date': datetime.now().isoformat()}],
                        previous_owners=0
                    )
                    cars.append(car)
                    
                except Exception as e:
                    logger.debug(f"Erreur extraction Argus: {e}")
                    continue
                    
        except Exception as e:
            logger.debug(f"Erreur extraction Argus: {e}")
        
        return cars

    def _go_to_next_page_argus(self, page) -> bool:
        try:
            page.wait_for_timeout(2000)
            next_selectors = [
                'a:has-text("Suivant")',
                'button:has-text("Suivant")',
                'a[aria-label="Page suivante"]',
                '.pagination a:has-text("›")',
                '.pagination a:has-text("»")',
                '.pagination .next a',
                '.pagination .next',
                '[data-testid="pagination-next"]',
            ]
            for sel in next_selectors:
                try:
                    btn = page.locator(sel).first
                    if btn.count() > 0 and btn.is_visible(timeout=1000):
                        if not btn.is_disabled():
                            btn.click()
                            page.wait_for_timeout(3000)
                            return True
                except:
                    continue
            return False
        except Exception as e:
            logger.debug(f"Pas de page suivante Argus: {e}")
            return False

    def _go_to_next_page(self, page) -> bool:
        try:
            page.wait_for_timeout(2000)
            next_selectors = [
                'button:has-text("Suivant")',
                'button[aria-label="Page suivante"]',
                'a[aria-label="Page suivante"]',
                '.pagination button:has-text("›")',
                '.pagination a:has-text("›")',
                'button:has-text("Next")',
                'button:has-text(">")',
                '[data-testid="pagination-next"]',
                '.pagination-next',
                'nav[aria-label="Pagination"] button:last-child',
            ]
            for sel in next_selectors:
                try:
                    btn = page.locator(sel).first
                    if btn.count() > 0 and btn.is_visible(timeout=1000):
                        if not btn.is_disabled():
                            btn.click()
                            page.wait_for_timeout(3000)
                            return True
                except:
                    continue
            return False
        except Exception as e:
            logger.debug(f"Pas de page suivante: {e}")
            return False

    def _accept_cookies(self, page):
        try:
            selectors = [
                'button:has-text("Accepter")',
                'button:has-text("Accepter tout")',
                'button:has-text("Tout accepter")',
                '[data-testid="accept-cookies"]',
                '#onetrust-accept-btn-handler',
            ]
            for sel in selectors:
                try:
                    btn = page.locator(sel).first
                    if btn.is_visible(timeout=2000):
                        btn.click()
                        logger.info("Cookies acceptés")
                        page.wait_for_timeout(1000)
                        break
                except:
                    continue
        except Exception as e:
            logger.debug(f"Pas de bannière cookies: {e}")

    def _extract_year(self, text: str) -> int:
        if not text:
            return 0
        matches = re.findall(r'\b(20[12]\d)\b', text)
        if matches:
            return int(matches[0])
        return 0

    def _extract_fuel_type(self, text: str) -> str:
        if not text:
            return ''
        text_lower = text.lower()
        if any(w in text_lower for w in ['plug-in', 'phev', 'mhev', 'hybrid', 'hybride', 'e-hybrid', 'e-hybride', 'twin engine', 'tce', 'full hybrid', 'mild hybrid']):
            return 'Hybrid'
        electric_models = ['zoe', 'e-tron', 'i3', 'leaf', 'model 3', 'model y', 'model s', 'model x', 'id.3', 'id.4', 'id.5', 'e-208', 'e-2008', 'corsa-e', '500e', 'megane e-tech']
        if any(m in text_lower for m in electric_models):
            return 'Electric'
        if any(w in text_lower for w in ['electric', 'électrique', 'zero emission']):
            return 'Electric'
        if any(w in text_lower for w in ['diesel', 'dci', 'tdi', 'hdi', 'cdi', 'jtd', 'crdi', 'd4d']):
            return 'Diesel'
        return 'Petrol'

    def _extract_transmission(self, text: str) -> str:
        if not text:
            return ''
        text_lower = text.lower()
        if any(w in text_lower for w in ['automatic', 'automatique', 'dsg', 'tiptronic', 'bva', 'cvt', 'auto', 'pdg', '7g', '8g', '9g']):
            return 'Automatic'
        return 'Manual'

    def _extract_price(self, text: str) -> Optional[float]:
        if not text:
            return None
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

    def _parse_mileage(self, text: str) -> int:
        if not text:
            return 0
        cleaned = re.sub(r'[^\d]', '', text.replace('\u202f', '').replace(' ', ''))
        try:
            val = int(cleaned)
            if 0 <= val <= 1000000:
                return val
        except:
            pass
        return 0

    def _extract_year_from_text(self, text: str) -> int:
        if not text:
            return 0
        matches = re.findall(r'\b(20[12]\d)\b', text)
        if matches:
            return int(matches[0])
        return 0

    def find_new_and_dropped(self, cars: List[Car]) -> tuple:
        new_cars = []
        dropped_cars = []

        for car in cars:
            car_key = car.key

            if car_key not in self.seen_cars:
                self.seen_cars[car_key] = {
                    'car': asdict(car),
                    'first_seen': car.first_seen,
                    'notified': False
                }
                new_cars.append(car)
            else:
                stored = self.seen_cars[car_key]
                old_price = stored['car']['price']
                if car.price < old_price:
                    drop_pct = ((old_price - car.price) / old_price) * 100
                    if drop_pct >= self.filters.get('price_drop_threshold', 5):
                        stored['car']['price_history'].append({
                            'price': car.price,
                            'date': datetime.now().isoformat()
                        })
                        stored['car']['price'] = car.price
                        dropped_cars.append(car)
                stored['car']['price'] = car.price

        self._save_seen_cars()
        return new_cars, dropped_cars


class TelegramNotifier:
    def __init__(self, bot_token: str, chat_id: str):
        self.bot_token = bot_token
        self.chat_id = chat_id
        # Enlever le préfixe "bot" s'il est déjà présent dans le token
        normalized_token = bot_token
        if normalized_token.startswith("bot"):
            normalized_token = normalized_token[3:]
        self.api_url = f"https://api.telegram.org/bot{normalized_token}"

    def send_message(self, text: str, parse_mode: str = 'Markdown') -> bool:
        try:
            response = requests.post(
                f"{self.api_url}/sendMessage",
                json={'chat_id': self.chat_id, 'text': text, 'parse_mode': parse_mode, 'disable_web_page_preview': False},
                timeout=10
            )
            return response.ok
        except Exception as e:
            logger.error(f"Erreur Telegram: {e}")
            return False

    def send_car(self, car: Car, is_new: bool = True, drop_pct: float = 0, elapsed: float = 0, market_analysis: Optional[Dict] = None) -> bool:
        emoji = "🆕" if is_new else "📉"
        action = "Nouvelle voiture" if is_new else "Baisse de prix"

        details = []
        if car.year:
            details.append(f"📅 {car.year}")
        if car.mileage:
            details.append(f"📍 {car.mileage:,} km".replace(',', ' '))
        if car.fuel_type:
            details.append(f"⛽ {car.fuel_type}")
        if car.transmission:
            details.append(f"⚙️ {car.transmission}")
        if car.previous_owners:
            details.append(f"👤 {car.previous_owners} propriétaire(s)")

        lines = [
            f"{emoji} *{action}*",
            "",
            f"*{car.full_name}*",
            f"💰 *{car.price:,.0f} €*{'  (-{drop_pct:.1f}%)' if drop_pct > 0 else ''}",
            "  |  ".join(details) if details else "",
            f"📍 {car.location}" if car.location else "",
            "",
        ]

        if car.source != 'autohero':
            lines.append(f"🔗 Source: *{car.source}*")

        lines.append("")
        lines.append(f"[🔗 Voir l'annonce]({car.url})")
        lines.append("")
        lines.append(f"⏱ *{elapsed:.0f}s*")

        text = "\n".join([l for l in lines if l])

        try:
            response = requests.post(
                f"https://api.telegram.org/bot{self.bot_token}/sendMessage",
                json={'chat_id': self.chat_id, 'text': text, 'parse_mode': 'Markdown', 'disable_web_page_preview': False},
                timeout=10
            )
            return response.ok
        except Exception as e:
            logger.error(f"Erreur Telegram: {e}")
            return False

    def send_summary(self, new_count: int, dropped_count: int, elapsed: float = 0) -> bool:
        text = (
            f"✅ *Recherche terminée* ({datetime.now().strftime('%d/%m/%Y %H:%M')})\n\n"
            f"🆕 Nouvelles: {new_count}\n"
            f"📉 Baisses: {dropped_count}\n\n"
            f"⏱ *Durée totale: {elapsed:.0f}s*"
        )
        logger.info(f"Sending summary: {text}")
        return self.send_message(text)


def load_config() -> Dict:
    config_path = Path('config.yaml')
    if not config_path.exists():
        logger.error("config.yaml introuvable")
        sys.exit(1)
    with open(config_path, 'r', encoding='utf-8') as f:
        return yaml.safe_load(f)


def validate_config(config: Dict) -> bool:
    telegram = config.get('telegram', {})
    if not telegram.get('bot_token') or not telegram.get('chat_id'):
        logger.error("Telegram bot_token et chat_id requis")
        return False
    return True


def main():
    start_time = time.time()
    logger.info("🚗 Multi-Source Car Scraper démarré")

    config = load_config()
    if not validate_config(config):
        sys.exit(1)

    scraper = MultiSourceScraper(config)

    logger.info("🔍 Scraping en cours...")
    cars = scraper.scrape()
    logger.info(f"Trouvé {len(cars)} voitures correspondant aux critères")

    new_count = len([c for c in cars if c.get("is_new")])
    dropped_count = len([c for c in cars if not c.get("is_new")])

    notifier = TelegramNotifier(config['telegram']['bot_token'], config['telegram']['chat_id'])
    notifier.send_summary(new_count, dropped_count, elapsed=time.time() - start_time)

    logger.info("✅ Terminé")


if __name__ == '__main__':
    main()