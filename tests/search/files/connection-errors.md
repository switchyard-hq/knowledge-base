# Connection errors

## ERR_CONN_4010

The client closed the connection before the server answered. Raise the client's read timeout to 30 seconds.

## ERR_CONN_4011

The server refused the connection because its connection pool is full. Add a replica or lower the pool's idle time.

## ERR_CONN_4012

The TLS handshake failed because the certificate has expired. Renew it with the certificate tool and restart the proxy.

## ERR_CONN_4013

The host name could not be resolved. Check the DNS record and flush the resolver's cache.

## ERR_CONN_4014

The connection was reset by a firewall between the two networks. Ask the network team to open the port.

## ERR_AUTH_2001

The access token has expired. Sign in again to get a new one.

## ERR_AUTH_2002

The access token was signed with a key the server does not know. Download the current signing keys.
