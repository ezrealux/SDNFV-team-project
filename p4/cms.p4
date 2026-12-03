/*
 * Count-Min Sketch on BMv2 (v1model).
 *
 * key       : IPv4 srcAddr
 * update    : count[j][h_j(key)] += c_t   (c_t = 1 packet 或 packet_length bytes)
 * 執行期參數（controller 以 register_write 設定，不需重新編譯）：
 *   cfg[0] = w           使用中的寬度（1..W_MAX）
 *   cfg[1] = d           使用中的列數（0..D_MAX；0 = 停用）
 *   cfg[2] = hash_mode   0 = pairwise ((a*x+b) mod p) mod w；1 = salted CRC32: crc32({seed, x}) mod w
 *   cfg[3] = count_mode  0 = packets；1 = bytes
 *   hash_a[j], hash_b[j] : pairwise 參數（< p）
 *   hash_seed[j]         : CRC32 salt
 */
#include <core.p4>
#include <v1model.p4>

#ifndef D_MAX
#define D_MAX 8
#endif
#ifndef W_MAX
#define W_MAX 8192
#endif
#if D_MAX != 8
#error "CMS_ROW(0..7) is unrolled for D_MAX = 8"
#endif

const bit<16> TYPE_IPV4 = 0x0800;
const bit<64> PRIME_P = 4294967311;   // 2^32 + 15，大於 IPv4 key universe

header ethernet_t {
    bit<48> dstAddr;
    bit<48> srcAddr;
    bit<16> etherType;
}

header ipv4_t {
    bit<4>  version;
    bit<4>  ihl;
    bit<8>  diffserv;
    bit<16> totalLen;
    bit<16> identification;
    bit<3>  flags;
    bit<13> fragOffset;
    bit<8>  ttl;
    bit<8>  protocol;
    bit<16> hdrChecksum;
    bit<32> srcAddr;
    bit<32> dstAddr;
}

struct headers {
    ethernet_t ethernet;
    ipv4_t     ipv4;
}

struct metadata {
    bit<32> w;
    bit<32> d;
    bit<32> hash_mode;
    bit<32> count_mode;
    bit<32> inc;
    bit<64> x_hi;
    bit<64> x_lo;
    bit<64> a;
    bit<64> b;
    bit<64> t;
    bit<32> seed;
    bit<32> idx;
    bit<32> cnt;
    bit<64> total;
}

parser MyParser(packet_in packet, out headers hdr, inout metadata meta,
                inout standard_metadata_t standard_metadata) {
    state start {
        packet.extract(hdr.ethernet);
        transition select(hdr.ethernet.etherType) {
            TYPE_IPV4: parse_ipv4;
            default: accept;
        }
    }
    state parse_ipv4 {
        packet.extract(hdr.ipv4);
        transition accept;
    }
}

control MyVerifyChecksum(inout headers hdr, inout metadata meta) {
    apply { }
}

/* 第 J 列：算 bucket index，並把 inc 加到 row<J>[index] */
#define CMS_ROW(J)                                                                     \
    if (meta.d > J) {                                                                  \
        if (meta.hash_mode == 0) {                                                     \
            hash_a.read(meta.a, J);                                                    \
            hash_b.read(meta.b, J);                                                    \
            /* (a*x) mod p，x 拆成兩個 16-bit 以免 64-bit 溢位 */                        \
            meta.t = meta.a * meta.x_hi;                                               \
            hash(meta.t, HashAlgorithm.identity, (bit<64>)0, {meta.t}, PRIME_P);       \
            meta.t = (meta.t << 16) + meta.a * meta.x_lo + meta.b;                     \
            hash(meta.t, HashAlgorithm.identity, (bit<64>)0, {meta.t}, PRIME_P);       \
            hash(meta.idx, HashAlgorithm.identity, (bit<32>)0, {meta.t}, meta.w);      \
        } else {                                                                       \
            hash_seed.read(meta.seed, J);                                              \
            hash(meta.idx, HashAlgorithm.crc32, (bit<32>)0,                            \
                 {meta.seed, hdr.ipv4.srcAddr}, meta.w);                               \
        }                                                                              \
        row##J.read(meta.cnt, meta.idx);                                               \
        row##J.write(meta.idx, meta.cnt + meta.inc);                                   \
    }

control MyIngress(inout headers hdr, inout metadata meta,
                  inout standard_metadata_t standard_metadata) {
    register<bit<32>>(4) cfg;
    register<bit<64>>(D_MAX) hash_a;
    register<bit<64>>(D_MAX) hash_b;
    register<bit<32>>(D_MAX) hash_seed;
    register<bit<64>>(1) total;          // ||a||_1
    register<bit<32>>(W_MAX) row0;
    register<bit<32>>(W_MAX) row1;
    register<bit<32>>(W_MAX) row2;
    register<bit<32>>(W_MAX) row3;
    register<bit<32>>(W_MAX) row4;
    register<bit<32>>(W_MAX) row5;
    register<bit<32>>(W_MAX) row6;
    register<bit<32>>(W_MAX) row7;

    action drop() {
        mark_to_drop(standard_metadata);
    }

    action set_egress(bit<9> port) {
        standard_metadata.egress_spec = port;
    }

    table fwd {
        key = { hdr.ipv4.dstAddr : exact; }
        actions = { set_egress; drop; }
        default_action = drop();
        size = 64;
    }

    apply {
        if (!hdr.ipv4.isValid()) {
            drop();
            return;
        }
        fwd.apply();

        {
            cfg.read(meta.w, 0);
            cfg.read(meta.d, 1);
            cfg.read(meta.hash_mode, 2);
            cfg.read(meta.count_mode, 3);
            if (meta.w == 0) {
                meta.d = 0;   // 尚未設定
            }
            if (meta.count_mode == 0) {
                meta.inc = 1;
            } else {
                meta.inc = standard_metadata.packet_length;
            }
            meta.x_hi = (bit<64>)(hdr.ipv4.srcAddr >> 16);
            meta.x_lo = (bit<64>)(hdr.ipv4.srcAddr & 0xffff);

            CMS_ROW(0)
            CMS_ROW(1)
            CMS_ROW(2)
            CMS_ROW(3)
            CMS_ROW(4)
            CMS_ROW(5)
            CMS_ROW(6)
            CMS_ROW(7)

            if (meta.d > 0) {
                total.read(meta.total, 0);
                total.write(0, meta.total + (bit<64>)meta.inc);
            }
        }
    }
}

control MyEgress(inout headers hdr, inout metadata meta,
                 inout standard_metadata_t standard_metadata) {
    apply { }
}

control MyComputeChecksum(inout headers hdr, inout metadata meta) {
    apply { }
}

control MyDeparser(packet_out packet, in headers hdr) {
    apply {
        packet.emit(hdr.ethernet);
        packet.emit(hdr.ipv4);
    }
}

V1Switch(MyParser(), MyVerifyChecksum(), MyIngress(), MyEgress(),
         MyComputeChecksum(), MyDeparser()) main;
