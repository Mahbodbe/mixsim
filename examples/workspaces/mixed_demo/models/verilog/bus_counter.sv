module bus_counter #(parameter int WIDTH = 4) (
    input  logic clk,
    input  logic en,
    output logic [WIDTH-1:0] q,
    output logic tc
);
    always_ff @(posedge clk) begin
        if (en) q <= q + 1'b1;
    end
    assign tc = (q == {WIDTH{1'b1}}) & en;
endmodule
