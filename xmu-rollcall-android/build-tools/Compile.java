import javax.tools.ToolProvider;
class Compile {
    public static void main(String[] args){
        System.exit(ToolProvider.getSystemJavaCompiler().run(null, System.out, System.err, args));
    }
}
