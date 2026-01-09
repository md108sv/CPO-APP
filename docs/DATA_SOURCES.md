# Data Sources Guide

This document details the data sources available for UK EV charger utilisation analysis, including legal considerations and technical approaches.

## Official Open Data

### National Chargepoint Registry (NCR)

**URL**: https://chargepoints.dft.gov.uk/

The NCR is the UK government's official database of public EV charge points, mandated under the Public Charge Point Regulations 2023.

**What's Available**:
- Location data (address, coordinates)
- Charger specifications (power, connector types)
- CPO information
- Basic status (in service/out of service)

**Limitations**:
- No real-time availability
- Updates may lag behind reality
- Some data quality issues

**Legal Status**: ✅ Explicitly open data, free to use

**API Access**:
```
GET https://chargepoints.dft.gov.uk/api/retrieve/registry/format/json
```

### NAPTAN (National Public Transport Access Nodes)

Contains transport interchange data that can help identify EV charging at service stations.

**Legal Status**: ✅ Open Government Licence

## CPO APIs

### Gridserve Electric Highway

**Network**: ~100 UK motorway service stations
**Power**: 60-350kW DC

**Data Access**:
- Public map at gridserve.com/electric-highway
- JSON API discovered via browser network inspection
- Map tiles with location markers

**Endpoint Pattern**:
```
GET https://www.gridserve.com/api/chargers
GET https://api.gridserve.com/v1/locations
```

**Status Refresh**: Approximately 2-5 minutes

**Legal Considerations**:
- No explicit API documentation
- Standard website ToS applies
- Respect rate limits

### Ionity

**Network**: ~50 UK sites (pan-European network)
**Power**: 350kW HPC

**Data Access**:
- Mobile app API
- Website map API
- OCPI for roaming partners

**Endpoint Pattern**:
```
GET https://api.ionity.eu/v1/stations?country=GB
```

**Status Refresh**: Near real-time

**Legal Considerations**:
- App API may require authentication
- Public map data is accessible
- OCPI access requires partnership

### BP Pulse

**Network**: 9,000+ charge points (UK's largest)
**Power**: 7kW - 300kW

**Data Access**:
- App API (authenticated)
- Website map
- OCPI via roaming partners

**Endpoint Pattern**:
```
GET https://api.bp.com/charge/v1/locations
```

**Status**: Near real-time for app users

**Legal Considerations**:
- Full API requires app authentication
- Public map has limited data
- Part of Polar network roaming

### Instavolt

**Network**: ~1,500 chargers
**Power**: 50-125kW DC

**Data Access**:
- Public map API
- No authentication required
- Simple REST endpoint

**Endpoint Pattern**:
```
GET https://www.instavolt.co.uk/api/locations
```

**Status**: Updated every few minutes

**Legal Considerations**:
- No explicit API terms
- Reasonable use expected

### Tesla Superchargers (Open to All)

**Network**: Expanding "Open to All" sites
**Power**: 150-250kW

**Data Access**:
- Public location API
- Status requires Tesla app authentication

**Endpoint Pattern**:
```
GET https://www.tesla.com/cua-api/supercharger/v1/locations
```

**Legal Considerations**:
- Public location data accessible
- Real-time status requires Tesla account
- "Open to All" sites have CCS connectors

### Shell Recharge (via OCPI)

**Network**: Growing UK network
**Power**: Various

**Data Access**:
- OCPI standard endpoints
- Requires roaming agreement or token

**Legal Considerations**:
- OCPI access typically requires partnership
- Public map provides basic location data

## Aggregators

### Zapmap

**URL**: https://www.zap-map.com/

**What They Provide**:
- Comprehensive UK charger database
- User-reported status
- Route planning

**Data Access**:
- Commercial API (paid)
- Website scraping possible but against ToS

**Legal Status**: ⚠️ Commercial terms, not for scraping

### Open Charge Map

**URL**: https://openchargemap.org/

**What They Provide**:
- Crowdsourced global charger database
- Open API

**Data Access**:
```
GET https://api.openchargemap.io/v3/poi?countrycode=GB
```

**Legal Status**: ✅ Open data, attribution required

**Limitations**:
- Crowdsourced data quality varies
- Real-time status not reliable

## OCPI (Open Charge Point Interface)

OCPI is an open protocol for EV charging data exchange. Many CPOs support it for roaming interoperability.

### OCPI Endpoints

```
/versions              - Protocol versions
/locations             - Charge point locations
/locations/{id}        - Single location
/locations/{id}/evses  - EVSEs at location
/sessions              - Charging sessions (authenticated)
/cdrs                  - Charge detail records (authenticated)
```

### Access Requirements

- Typically requires partnership agreement
- Token-based authentication
- Available through eMSP/CPO platforms

### UK OCPI Networks

| CPO | OCPI Support |
|-----|--------------|
| Shell Recharge | Yes |
| Fastned | Yes |
| Ionity | Yes (partners) |
| Gridserve | Partial |
| BP Pulse | Yes (via Polar) |

## Legal & Ethical Framework

### UK Legal Requirements

Under the **Public Charge Point Regulations 2023**, CPOs must:

1. Publish real-time availability data in "open and accessible format"
2. Submit data to the National Chargepoint Registry
3. Provide 24/7 helpline access
4. Enable contactless payment

This creates a legal basis for expecting charger data to be publicly accessible.

### Ethical Scraping Guidelines

1. **Respect robots.txt**: Check and honour directives
2. **Rate limiting**: Max 30 requests/minute per domain
3. **Caching**: Cache responses to reduce load
4. **User-Agent**: Identify your scraper with contact info
5. **Off-peak hours**: Prefer polling during low-traffic times
6. **Minimal data**: Only collect what's needed

### Terms of Service

Always review ToS for each CPO. Common restrictions include:
- Commercial use limitations
- Redistribution prohibitions
- Authentication requirements

### GDPR Considerations

This platform does **not** collect:
- User personal data
- Individual charging session data
- Payment information
- Vehicle identifiers

Only aggregated charger status and utilisation metrics are collected.

## Data Quality Considerations

### Freshness

| Source | Update Frequency |
|--------|-----------------|
| NCR | Daily-Weekly |
| CPO APIs | 1-5 minutes |
| OCPI | Real-time |
| Aggregators | Variable |

### Accuracy

- **Location data**: Generally accurate
- **Power ratings**: Usually correct
- **Real-time status**: Varies by CPO (some have delays)
- **Connector types**: Sometimes misclassified

### Completeness

- NCR: ~95% of public chargers (mandatory registration)
- Individual CPO APIs: 100% of their own network
- Aggregators: Variable coverage

## Recommended Approach

1. **Start with NCR**: Get baseline of all UK chargers
2. **Add CPO APIs**: For real-time status on priority networks
3. **Use OCPI where available**: Standardised, reliable data
4. **Cross-reference**: Validate data across sources
5. **Monitor quality**: Track data freshness and accuracy

## Fallback Strategies

When CPO APIs are blocked or unavailable:

1. **NCR fallback**: Use registry data (no real-time status)
2. **Reduced polling**: Lower frequency if rate-limited
3. **Alternative endpoints**: Try mobile app APIs vs web APIs
4. **Partner data**: Some eMSPs share aggregated data
5. **Manual updates**: Accept reduced granularity

## Future Data Sources

Upcoming opportunities:
- **DfT Open Data Portal**: Expected enhanced NCR API
- **Smart Grid integration**: Real-time power data
- **V2G networks**: Bidirectional charging data
- **DNO connections**: Grid capacity information
