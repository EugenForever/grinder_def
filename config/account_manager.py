import json
import os
import logging
from typing import List, Dict, Any

logger = logging.getLogger(__name__)

class AccountManager:
    def __init__(self, config_path: str = None):
        if config_path:
            self.config_path = config_path
        else:
            # Default path relative to project root
            from utils.helpers import get_project_root
            project_dir = get_project_root()
            self.config_path = os.path.join(project_dir, 'mexc trader', 'config.json')
            
    def load_accounts(self) -> List[Dict[str, Any]]:
        """Load accounts from config.json"""
        try:
            if os.path.exists(self.config_path):
                with open(self.config_path, 'r', encoding='utf-8') as f:
                    return json.load(f)
            return []
        except Exception as e:
            logger.error(f"Error loading accounts: {e}")
            return []

    def save_accounts(self, accounts: List[Dict[str, Any]]) -> bool:
        """Save accounts to config.json"""
        try:
            # Ensure directory exists
            os.makedirs(os.path.dirname(self.config_path), exist_ok=True)
            
            with open(self.config_path, 'w', encoding='utf-8') as f:
                json.dump(accounts, f, indent=4, ensure_ascii=False)
            return True
        except Exception as e:
            logger.error(f"Error saving accounts: {e}")
            return False

    def update_account_status(self, account_name: str, enabled: bool) -> bool:
        """Update enabled status for a specific account"""
        accounts = self.load_accounts()
        updated = False
        for acc in accounts:
            if acc.get('name') == account_name:
                acc['enabled'] = enabled
                updated = True
                break
        
        if updated:
            return self.save_accounts(accounts)
        return False
