package com.otterworks.auth.service;

import com.otterworks.auth.entity.User;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;

/** Placeholder until a delivery channel exists. The token is a credential, so it is not logged. */
@Component
public class LoggingMagicLinkSender implements MagicLinkSender {

  private static final Logger log = LoggerFactory.getLogger(LoggingMagicLinkSender.class);

  @Override
  public void send(User user, String token) {
    log.warn("No magic-link delivery channel configured; link not sent to user: {}", user.getId());
  }
}
