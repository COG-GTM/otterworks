package com.otterworks.auth.service;

import com.otterworks.auth.entity.User;

/**
 * Delivers a magic-link token to its owner. Implementations should return promptly: only known
 * emails reach this call, so a slow send would reveal which addresses have accounts.
 */
public interface MagicLinkSender {
  void send(User user, String token);
}
