#pragma once

#include <aws/core/auth/AWSCredentialsProvider.h>
#include <aws/core/http/HttpTypes.h>
#include <aws/s3/S3Client.h>

#include "core/config.hpp"

class S3Factory {
public:
    // SeaweedFS/MinIO contract for Tachyon:
    // - Path-style addressing (disable virtual-host style)
    // - Plain HTTP
    // - Fixed local endpoint and region
    static constexpr const char* kSeaweedEndpoint = "127.0.0.1:9000";
    static constexpr const char* kSeaweedRegion = "us-east-1";

    static Aws::S3::S3Client CreateClient() {
        return CreateClient(TachyonConfig::Get(), 64);
    }

    static Aws::S3::S3Client CreateClient(const TachyonConfig& config, unsigned max_connections) {
        Aws::S3::S3ClientConfiguration client_config;
        client_config.endpointOverride = kSeaweedEndpoint;
        client_config.scheme = Aws::Http::Scheme::HTTP;
        client_config.region = kSeaweedRegion;
        client_config.useVirtualAddressing = false;  // force path-style
        client_config.maxConnections = max_connections;

        return Aws::S3::S3Client(
            Aws::Auth::AWSCredentials(
                config.s3_access_key.c_str(),
                config.s3_secret_key.c_str()
            ),
            nullptr,
            client_config
        );
    }
};
